#!/usr/bin/env python3
"""CLI-owned symbolic SOP runtime; skills supply controller.py and optional config.json."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import sys
from types import SimpleNamespace

from common import MULTICA
import monitor
from sop_artifacts import ensure_command as ensure_command, publish_artifacts
from sop_failure import write_failure
from sop_protocol import (PATTERNS, SOPError, agent_decision, arguments, callback, exception_result,
                          finished_instruction, redact, response, validate_result)
from sop_state import delete_state, multica, read_state, render_questionnaire, respondent, save_state, state_key


ROOT = None
STATE_DIR = None
SOP_NAME = None


def validate_package():
    required = ('SKILL.md', 'controller.py')
    for name in required:
        path = ROOT / name
        if not path.is_file() or not path.read_text().strip():
            raise ValueError('Incomplete symbolic SOP: ' + name)
        if name.endswith('.py'):
            compile(path.read_text(), str(path), 'exec')
    config = ROOT / 'config.json'
    if config.exists():
        value = json.loads(config.read_text())
        if not isinstance(value, dict):
            raise ValueError('config.json must be an object')
    return SOP_NAME


def load_controller():
    name = validate_package()
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("sop_controller", ROOT / "controller.py")
    controller = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(controller)
    controller.SOP_NAME = name
    from sop import Workflow
    if not isinstance(getattr(controller, 'workflow', None), Workflow):
        raise ValueError('Controller must export a Workflow object named workflow')
    return controller


def help_output(context):
    context['help'] = True
    state = read_state(context)
    if state:
        context['state'] = state
        output = state.get('output', state)
        render_questionnaire(context, output, refresh=True)
        return json.dumps(redact(agent_decision(output)), allow_nan=False)
    return (ROOT / 'SKILL.md').read_text(encoding='utf-8').split('---', 2)[2].strip()


def assertion_before(workflow, context):
    context['assertion'] = {'boundary': 'before'}
    initial = workflow.before(context)
    context.pop('assertion')
    return initial


def assertion_after(workflow, context, args, initial, result):
    context['assertion'] = {'boundary': 'after', 'initial': initial,
                            'args': vars(args), 'result': result,
                            'path_args': {name: isinstance(value, list) for name, value in vars(args).items()
                                          if isinstance(value, Path) or isinstance(value, list) and value and isinstance(value[0], Path)}}
    workflow.after(context, args, initial, result)
    context.pop('assertion')


def recovery_result(receipt, status, context):
    blocked = status == 'blocked'
    detail = receipt['error']
    if blocked:
        instruction = 'Assertion still fails. Return the evidence to the calling SOP for a fixture and correction.'
        own_name = validate_package()
        target = ROOT.parent / 'multica-surface-block' / 'SKILL.md'
        next_step = callback(SOP_NAME, instruction)
        if own_name != target.parent.name and target.is_file():
            argv = ['multica', 'sop', 'run', 'multica-surface-block']
            next_step['command'] = shlex.join(argv)
        else:
            next_step['instruction'] += ' Use the calling SOP or parent recovery path; do not recurse into this failed SOP.'
    else:
        repair_args = ['repaired']
        next_step = callback(SOP_NAME, 'Correct the unmet assertion, reconcile writes, preserve a fixture, then run repaired once.',
                             repair_args)
    return {'ok': False, 'accepted': False, 'finished': False, 'blocked': blocked,
            'status': status, 'state_changed': False, 'error': detail, 'next_step': next_step,
            'evidence': {'issue_id': context['issue_id'], 'key': state_key(context)},
            'external_write_attempted': receipt.get('external_write_attempted', False),
            'data': receipt.get('assertion', {}).get('result', {}).get('data')}


def handoff(workflow, args, context):
    """Invoke the explicit hook only if every available choice names the same agent."""
    choices = {owners for _, owners in context.get('choice_owners', ())}
    if len(choices) != 1:
        return
    owners = choices.pop()
    if len(owners) == 1 and owners[0] not in ('member', context['agent_id']):
        workflow.handoff(args, context, owners[0])


def transition(args, context, controller):
    from sop import Completed, validate_delivery
    workflow = controller.workflow
    phases = set(workflow.states)
    state = read_state(context, phases | {'error', 'blocked', workflow.FINISHED})
    before = state.get('status')
    context['prior_status'] = before
    phase = before or workflow.initial
    if args.event != 'init':
        context['respondent'] = respondent(context, state)
    context['state'] = state
    if phase not in {'error', 'blocked'} and workflow.is_finished(phase):
        return {'ok': True, 'status': phase, 'finished': True, 'state_changed': False,
                'next_step': callback(SOP_NAME, finished_instruction(controller))}
    receipt = None
    if phase in {'error', 'blocked'}:
        receipt = state['recovery']
        if receipt['issue_id'] != context['issue_id']:
            raise SOPError('wrong_recovery', 'Assertion receipt belongs to another issue')
        if phase == 'blocked' or args.event == 'init':
            return recovery_result(receipt, before, context)
        if args.event != 'repaired':
            raise SOPError('invalid_transition', 'Use the returned repaired callback after correcting the assertion')
        context['argv'] = receipt['argv']
        phase = receipt['phase']
        args = arguments(receipt['argv'], controller)

    def cli(*command, write=False):
        record = {'argv': list(command), 'write': write, 'succeeded': False}
        context.setdefault('commands', []).append(record)
        output = multica(*command)
        record['succeeded'] = True
        return output

    context.update(cli=cli, error=SOPError, save_state=lambda: save_state(context, state))
    invalid = None
    try:
        if receipt and receipt['assertion']['boundary'] == 'after':
            saved = receipt['assertion']
            result = saved['result']
            values = dict(saved['args'])
            for name, multiple in saved['path_args'].items():
                values[name] = [Path(value) for value in values[name]] if multiple else Path(values[name])
            assertion_after(workflow, context, SimpleNamespace(**values), saved['initial'], result)
        else:
            context['phase'] = phase
            context['args'] = args
            result = None
            try:
                initial = assertion_before(workflow, context)
            except Completed as error:
                context.pop('assertion', None)
                initial = context.get('initial')
                result = error.result
            if result is None:
                if args.error is not None or args.error_file is not None:
                    message = args.error if args.error is not None else args.error_file.read_text(encoding='utf-8')
                    hint = next((hint for pattern, hint in PATTERNS if re.search(pattern, message)), None)
                    raise SOPError('action_error', message or 'Agent reported an empty error', hint)
                if args.event == 'quit' and phase == workflow.initial and not args.extra:
                    delete_state(context)
                    context['quitted'] = True
                    context['state'] = state
                    message = f'SoP {controller.SOP_NAME} quitted'
                    raise SOPError('quitted', message, message)
                try:
                    if before is None and args.event != 'init':
                        raise SOPError('invalid_transition', 'Start this SOP with a bare call or init before choosing an option')
                    result = workflow.step(args, context, phase)
                except SOPError as error:
                    if error.code not in {'invalid_input', 'invalid_transition'}:
                        raise
                    context['failure'] = error
                    invalid = {'code': error.code, 'message': str(error)}
                    result = workflow.guidance(workflow.states[phase], context)
                    result['accepted'] = False
            validate_result(result, phase, workflow, args)
            if invalid is None and (args.event != 'init' or result['phase'] != phase):
                assertion_after(workflow, context, args, initial, result)
    except AssertionError as error:
        if 'assertion' not in context:
            raise
        failure = exception_result(error, context)
        status = 'blocked' if receipt else 'error'
        saved = {'issue_id': context['issue_id'], 'phase': phase, 'argv': context['argv'],
                 'assertion': context['assertion'],
                 'error': failure['error'], 'external_write_attempted': failure['external_write_attempted']}
        state.update(status=status, recovery=saved)
        result = recovery_result(saved, status, context)
        result['state_changed'] = True
        return result
    finally:
        context.pop('cli', None)
        context.pop('error', None)
        context.pop('save_state', None)
    if result['phase'] == workflow.initial:
        result.setdefault('alternatives', []).append({'instruction': 'Stop this SOP.', 'callback': ['quit']})
    next_phase = result.pop('phase')
    if next_phase == workflow.FINISHED:
        result['instruction'] = finished_instruction(controller)
    result.setdefault('accepted', True)
    status = next_phase if result['accepted'] or receipt else before
    result['next_step'] = callback(SOP_NAME, result.pop('instruction'), result.pop('callback', None))
    result['next_step']['option_instruction'] = result.pop('callback_instruction', None)
    alternatives = result.pop('alternatives', [])
    if alternatives:
        result['next_step']['alternatives'] = [callback(SOP_NAME, choice['instruction'], choice['callback'])
                                                for choice in alternatives]
    delivery = workflow.nodes[next_phase].delivery
    if callable(delivery):
        delivery = delivery(context)
        validate_delivery(delivery)
    if workflow.handoff and result['accepted'] and before != next_phase and not delivery and not context.get('handoff'):
        handoff(workflow, args, context)
    finished = workflow.is_finished(next_phase)
    changed = before != (None if finished else status)
    result.update(ok=invalid is None, status=status, finished=finished,
                  state_changed=changed, error=invalid)
    json.dumps(result, allow_nan=False)
    if delivery is not None and not finished:
        state['delivery'] = delivery
    else:
        state.pop('delivery', None)
    if changed:
        state.pop('recovery', None)
    state['status'] = status
    if result['accepted'] and args.event != 'init' and state.get('questionnaire'):
        state['questionnaire']['args'] = context['argv']
    return result


def main(argv=None):
    if os.path.isabs(MULTICA):
        os.environ['PATH'] = os.path.dirname(MULTICA) + os.pathsep + os.environ.get('PATH', '')
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ['--validate']:
        try:
            validate_package()
            load_controller().workflow.validate_graph(reply_guidance=True)
            print(json.dumps({'status': 'valid'}))
            return 0
        except Exception as error:
            print(json.dumps({'status': 'error', 'error': str(error)}))
            return 1
    context = {"skill": SOP_NAME, "agent_id": os.environ.get("MULTICA_AGENT_ID"),
               "issue_id": os.environ.get("MULTICA_ISSUE_ID"),
               "native_issue_id": os.environ.get("MULTICA_ISSUE_ID"),
               "native_comment_id": os.environ.get("MULTICA_COMMENT_ID"),
               "workspace_id": os.environ.get("MULTICA_WORKSPACE_ID"),
               "argv": argv, "sop_dir": ROOT, "state_dir": STATE_DIR}
    destination = os.environ.pop('MULTICA_SOP_FAILURE_FILE', None)
    controller = None
    try:
        if argv == ['--help']:
            context['skill'] = validate_package()
            print(help_output(context) if context['issue_id'] and context['workspace_id']
                  else (ROOT / 'SKILL.md').read_text(encoding='utf-8').split('---', 2)[2].strip())
            return 0
        if not context['workspace_id']:
            raise SOPError('missing_workspace_id', public_message='MULTICA_WORKSPACE_ID is required')
        controller = load_controller()
        context['skill'] = controller.SOP_NAME
        args = arguments(context['argv'], controller)
        if getattr(args, 'workspace', None) and args.workspace != context['workspace_id']:
            raise SOPError('wrong_workspace', '--workspace must match the native run workspace')
        context['issue_id'] = args.issue or context['native_issue_id']
        if not context['issue_id']:
            raise SOPError('missing_issue_id', 'Pass --issue <id> or set MULTICA_ISSUE_ID')
        context['controller_rules'] = 'Follow controller.workflow options and state prechecks.'
        context['args'] = args
        if args.help:
            print(help_output(context))
            return 0
        result = transition(args, context, controller)
    except Exception as error:
        result = exception_result(error, context)
        if context.get('quitted'):
            result.update(status='quitted', state_changed=True, next_step=callback(SOP_NAME, str(error)))
    output = redact(response(result))
    rendered = redact(response(result, reply_guidance=False))
    try:
        if (controller and context.get('state') and not context.get('help')
                and (result.get('error') or {}).get('code') != 'unauthorized'):
            state = context['state']
            state['output'] = rendered
            if not context.get('state_deleted') and not context.get('state_write_failed'):
                save_state(context, state)
                if result['ok']:
                    if result.get('finished'):
                        delete_state(context)
                    else:
                        render_questionnaire(context, rendered)
    except Exception as error:
        result = exception_result(error, context)
        output = redact(response(result))
    context['output'] = rendered
    publish_artifacts(context, controller, result)
    print(redact(context['handoff']) if result['ok'] and context.get('handoff') and
          'this_round_reply_guidance' not in result else json.dumps(output, allow_nan=False))
    if result["ok"] and result.get("accepted", True):
        return 0
    if destination:
        write_failure(destination, context)
    return result.get("returncode", 1)


if __name__ == "__main__":
    sys.modules['wrapper'] = sys.modules[__name__]
    parser = argparse.ArgumentParser()
    parser.add_argument('--sop-dir', type=Path, required=True)
    parser.add_argument('--state-dir', type=Path, required=True)
    parser.add_argument('--name', required=True)
    boundary = sys.argv.index('--')
    engine = parser.parse_args(sys.argv[1:boundary])
    ROOT, STATE_DIR, SOP_NAME = engine.sop_dir.resolve(), engine.state_dir.resolve(), engine.name
    sys.exit(main(sys.argv[boundary + 1:]))
