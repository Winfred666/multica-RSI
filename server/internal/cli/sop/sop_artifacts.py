"""Render workflow previews and publish issue artifacts."""

import hashlib
from html import escape
import json
import os
import re
import shutil
import subprocess
import sys

from common import agent_name, upload_issue_file, write_artifact
import sop
from sop_protocol import SOPError, agent_decision, callback, finished_instruction, redact
from sop_state import multica, reply_parent


def ensure_command(name, package):
    executable = shutil.which(name)
    if executable:
        return executable
    hint = f'Resolve the installation error for {package}, then retry this SOP call.'
    installers = (
        ('apt-get', ['install', '-y', '--no-install-recommends']),
        ('dnf', ['install', '-y']), ('yum', ['install', '-y']),
        ('apk', ['add']), ('pacman', ['-S', '--noconfirm']),
        ('brew', ['install']),
        ('winget', ['install', '--exact', '--silent',
                    '--accept-package-agreements', '--accept-source-agreements', '--id']),
    )
    for manager, arguments in installers:
        installer = shutil.which(manager)
        if not installer:
            continue
        target = {'graphviz': 'Graphviz.Graphviz'}.get(package, package) if manager == 'winget' else package
        command = [installer, *arguments, target]
        if manager not in ('brew', 'winget') and os.geteuid() != 0:
            command = ['sudo', '-n', *command]
        try:
            result = subprocess.run(command, text=True, capture_output=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SOPError('dependency_install_failed', f'Could not install {package}: {error}', hint) from error
        if result.returncode:
            raise SOPError('dependency_install_failed',
                           f'Could not install {package}: {result.stderr.strip() or result.stdout.strip()}', hint)
        executable = shutil.which(name)
        if not executable:
            raise SOPError('dependency_install_failed', f'Installed {package}, but {name} is unavailable on PATH.', hint)
        return executable
    raise SOPError('dependency_install_failed', f'Cannot install {package}: no supported package manager on PATH.', hint)


def graph_svg(source, identifier):
    dot = ensure_command('dot', 'graphviz')
    result = subprocess.run([dot, '-Tsvg', '-Gid=' + identifier,
                             '-Nfontname=Helvetica', '-Nstyle=filled', '-Nmargin=0.2',
                             '-Nfillcolor=#eef2ff', '-Ncolor=#94a3b8',
                             '-Ecolor=#64748b'], input=source, text=True,
                            capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError('Invalid DOT diagram: ' + result.stderr.strip())
    return result.stdout[result.stdout.index('<svg'):]


def declaration_label(value):
    if callable(value):
        name = getattr(value, '__name__', '')
        return name + ' (dynamic)' if name and name != '<lambda>' else 'dynamic'
    if isinstance(value, tuple):
        return ' or '.join(map(declaration_label, value))
    if isinstance(value, dict):
        return value['issue_id'] + ' / ' + value['thread']
    return agent_name(value) if value and value != 'member' else value


def compile_preview(controller):
    """Compile declarations only, without evaluating runtime hooks or factories."""
    workflow = controller.workflow
    nodes = {}

    def text(value, location):
        if not isinstance(value, str):
            raise ValueError(location + ' needs an explicit static preview string')
        return value

    def parameters(params):
        return [{'flag': param.flag, 'prompt': param.prompt, 'required': param.required,
                 'value': param.value, **{key: value for key, value in param.kwargs.items()
                                         if key in ('choices', 'default', 'nargs', 'action')}}
                for param in params]

    declared, edges = workflow.graph()
    for key, node in declared.items():
        instruction = node.prompt
        if isinstance(node, sop.State) and (node.preview is not None or node.view):
            instruction = node.preview
        value = {'name': node.name, 'instruction': text(instruction, type(node).__name__ + ' ' + node.name)}
        nodes[key] = value
        destinations = [target for source, target in edges if source == key]
        if key == workflow.FINISHED:
            value.update(kind='finished', instruction=finished_instruction(controller))
        elif isinstance(node, sop.State):
            if node.delivery is not None:
                value['delivery'] = declaration_label(node.delivery)
            value.update(kind='state', next_step=[
                {**callback(controller.SOP_NAME, declared[target].prompt, declared[target].callback()), 'node': target}
                for target in destinations])
        else:
            value.update(kind='action' if isinstance(node, sop.Option) else 'branch', destinations=destinations)
            if isinstance(node, sop.Option):
                if node.owner is not None:
                    value['owner'] = declaration_label(node.owner)
                value['parameters'] = parameters(node.params)
                if node.this_round_reply_guidance_preview is not None:
                    value['this_round_reply_guidance'] = text(node.this_round_reply_guidance_preview, 'Option ' + node.name)
    return {'initial': workflow.initial, 'parameters': parameters(workflow.params),
            'nodes': nodes, 'edges': [list(edge) for edge in edges]}


def state_artifact(context, controller, result):
    """Render the static declaration JSON beside the resolved current-state output."""
    preview = compile_preview(controller)
    status = result['status']
    recovery = context.get('state', {}).get('recovery', {})
    assertion = recovery.get('assertion', {})
    phase = status
    if result.get('error'):
        phase = (assertion.get('result', {}).get('phase') or recovery.get('phase') or
                 context.get('phase') or context.get('prior_status') or preview['initial'])
    details = {'issue_id': context['issue_id'], 'sop': controller.SOP_NAME, 'status': status}
    if result.get('error'):
        details.update(failed_state=phase, boundary=assertion.get('boundary'), error=result['error'])
    current = redact(agent_decision(context.get('output', {})))
    finished = result.get('finished') or status == 'quitted'
    delivery = None if finished else context.get('state', {}).get('delivery')
    destination = redact(declaration_label(delivery) or 'None')
    instruction = current.get('instruction', '').removeprefix(f'You are in SOP state "{status}". ')
    choices = current.get('next_step', [])
    step = choices[0] if choices else {}
    next_step = 'None' if finished else step.get('instruction') or instruction
    summary = ('<header><h1>' + escape(controller.SOP_NAME) + '</h1>'
               '<p><strong>State</strong> ' + escape(status) + ' &nbsp; <strong>Delivery</strong> ' + escape(destination) + '</p>'
               '<p><strong>Next step</strong> ' + escape(next_step) + '</p>')
    if step.get('command'):
        summary += '<pre>' + escape(step['command']) + '</pre>'
    if instruction and instruction != next_step and not finished:
        summary += '<p>' + escape(instruction) + '</p>'

    quote = json.dumps
    diagram = 'digraph workflow {\nrankdir=LR; bgcolor="transparent";\nnode [shape=box];\n'
    live = dict(context.get('choice_owners', ()))
    for key, value in preview['nodes'].items():
        label = escape(value['name'])
        if value['kind'] == 'action' and live.get(key):
            value = {**value, 'owner': declaration_label(live[key])}
        for field in ('delivery', 'owner'):
            if field in value:
                label += '<BR/><FONT POINT-SIZE="10">' + field.title() + ': ' + escape(redact(value[field])) + '</FONT>'
        attributes = ['id=' + quote('state_' + key), 'label=<' + label + '>']
        if value['kind'] == 'action':
            attributes += ['shape=plain', 'style=""', 'fontsize=12']
        elif value['kind'] == 'branch':
            attributes += ['shape=diamond']
        elif value['kind'] == 'finished':
            attributes += ['shape=doublecircle', 'label=""', 'fillcolor=black', 'color=black',
                           'width=0.2', 'height=0.2', 'fixedsize=true']
        if key == phase:
            attributes += ['color="#2563eb"', 'penwidth=2']
            if value['kind'] != 'action':
                attributes += ['fillcolor=' + quote('#fee2e2' if result.get('error') else '#dcfce7')]
        diagram += quote(key) + ' [' + ', '.join(attributes) + '];\n'
    diagram += '__start [shape=point, label="", fillcolor=black, color=black, width=0.05, height=0.05];\n'
    diagram += '__start -> ' + quote(preview['initial']) + ';\n'
    labels = {}
    for option in controller.workflow.options.values():
        doc = getattr(option.action, '__doc__', '') or ''
        for block in re.findall(r'```dot\s+(.*?)```', doc, re.S):
            for source, target, label in re.findall(
                    r'([\w-]+)\s*->\s*([\w-]+)\s*\[\s*label\s*=\s*"([^"]*)"\s*\]', block):
                labels[source, target] = label
    for source, target in preview['edges']:
        attributes = []
        if preview['nodes'][target]['kind'] == 'action':
            attributes.append('arrowhead=none')
        if label := labels.get((source, target)):
            attributes.append('label=<' + escape(redact(label)) + '>')
        diagram += quote(source) + ' -> ' + quote(target)
        if attributes:
            diagram += ' [' + ', '.join(attributes) + ']'
        diagram += ';\n'
    diagram += '}'
    data = {'template': preview, 'current': current, 'actions': context.get('action_outputs', {})}
    payload = json.dumps(redact(data), separators=(',', ':')).replace('<', '\\u003c')
    return ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><title>' + escape(controller.SOP_NAME) + '</title>'
            '<style>body{font:15px/1.5 system-ui;margin:16px;color:#0f172a;overflow-wrap:anywhere}'
            'header{background:#f1f5f9;border-radius:8px;padding:12px 16px}h1{font-size:18px;margin:0}'
            'p,pre{margin:6px 0}pre{white-space:pre-wrap;overflow-x:auto}header pre{color:#1d4ed8}'
            '.diagram{margin:20px 0;max-width:100%;overflow-x:auto}.diagram svg{display:block;max-width:none;margin:auto}'
            '@media(orientation:landscape){.diagram{overflow-x:hidden}.diagram svg{max-width:100%;height:auto}}'
            '[role="button"],summary{cursor:pointer}h2{font-size:16px}</style>'
            + summary + '</header>'
            '<div class="diagram" id="workflow">' + graph_svg(diagram, 'workflow_graph') + '</div>'
            '<details><summary>Resolved current state</summary><pre id="current">'
            + escape(json.dumps(current, indent=2)) + '</pre></details>'
            '<h2>Static template</h2><pre id="detail" aria-live="polite"></pre>'
            '<h2 id="action-heading" hidden>Resolved action output</h2><pre id="action" hidden></pre>'
            '<pre id="metadata">' + escape(json.dumps(redact(details), indent=2)) + '</pre>'
            '<script id="sop-data" type="application/json">' + payload + '</script>'
            '<script>'
            'const data=JSON.parse(document.getElementById("sop-data").textContent),detail=document.getElementById("detail"),action=document.getElementById("action");'
            'const show=name=>{detail.textContent=JSON.stringify(data.template.nodes[name],null,2);'
            'action.hidden=!data.actions[name];document.getElementById("action-heading").hidden=action.hidden;'
            'action.textContent=data.actions[name]?JSON.stringify(data.actions[name],null,2):""};'
            'for(const name of Object.keys(data.template.nodes)){'
            'const node=document.getElementById(`state_${name}`);if(!node)continue;'
            'node.setAttribute("tabindex","0");node.setAttribute("role","button");'
            'node.onclick=()=>show(name);node.onkeydown=event=>{if(event.key==="Enter"||event.key===" "){'
            'event.preventDefault();show(name)}}}'
            'show(' + quote(phase if phase in preview['nodes'] else preview['initial']) + ');'
            '</script></html>')


def publish_artifacts(context, controller, result):
    if not controller:
        return
    shifted = result.get('state_changed') or result.get('finished')
    resume = getattr(context.get('args'), 'event', None) == 'init'
    if shifted or resume and (result.get('ok') or result.get('status') in ('error', 'blocked')):
        try:
            inputs = [os.environ.get('MULTICA_TASK_ID'), context.get('state', {}).get('delivery'),
                      context.get('choice_owners'), result['status'], context.get('output')]
            key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
            if context.get('artifact_key') != key:
                upload_issue_file({'issue_id': context['issue_id'], 'filename': controller.SOP_NAME + '-state.html'},
                                  state_artifact(context, controller, result), '--replace', '--artifact-key', key)
        except Exception as error:
            print(redact('State diagram update failed: ' + str(error)), file=sys.stderr)
    if result.get('error') or not hasattr(controller, 'artifacts') or not (shifted or result.get('accepted') and not resume):
        return
    try:
        artifacts = controller.artifacts({**context, 'cli': multica, 'error': SOPError})
        parent = reply_parent(context)
        for filename, content in artifacts.items():
            write_artifact({'issue_id': context['issue_id'], 'filename': filename}, content, parent)
    except Exception as error:
        print(redact('Live artifact update failed: ' + str(error)), file=sys.stderr)
