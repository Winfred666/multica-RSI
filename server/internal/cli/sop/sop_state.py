"""Issue metadata persistence and SOP questionnaires."""

import errno
import json
import math
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import time
from urllib.parse import urlencode

from common import MULTICA, cli, comment, request
from sop_protocol import SOPError, runtime_command


def multica(*args, resource='issue', state_timeout=None):
    command = ["multica", resource, *args, "--output", "json"]
    env = dict(os.environ, MULTICA_DEBUG='1') if state_timeout else None
    result = subprocess.run([MULTICA, *command[1:]], capture_output=True, text=True, timeout=state_timeout or 30, env=env)
    if result.returncode:
        message = result.stderr.strip() or result.stdout.strip()
        if state_timeout:
            message, _, debug = message.partition('\n[debug]')
            status = re.search(r'http: \w+ \S+ status=(\d{3})\b', debug)
            if transient_state_error(result.returncode, status[1] if status else message):
                raise ConnectionError(message.strip())
            raise SOPError('cli_error', message.strip() or 'Metadata write failed')
        raise SOPError("cli_error", f"{shlex.join(command)}: {message}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def transient_state_error(exit_code, message):
    if exit_code in (3, 5) or re.search(
            r'\b(400|401|403|409|422)\b|permission|denied|unauthorized|credential|auth(entication)? fail|'
            r'(invalid|bad|unknown) (token|arg|flag|request|option|command)|usage:', message, re.I):
        return False
    return exit_code in (2, 4) or bool(re.search(
        r'\b(404|408|429|5\d\d|vpn|dns|eof|oom|enomem)\b|proxy|connect|reset|tls|ssl|timeout|timed out|'
        r'no such host|name resolution|unreachable|hung up|out of memory|cannot allocate memory', message, re.I))


def retry_seconds(name, default):
    try:
        value = float(os.getenv(name, default))
        return value if math.isfinite(value) and value >= 0 else default
    except ValueError:
        return default


def set_state_metadata(issue_id, key, value):
    remaining = retry_seconds('FEATSSSHIP_NET_RETRY_SECONDS', 3600)
    cap = retry_seconds('FEATSSSHIP_NET_RETRY_MAX_SLEEP', 300)
    deadline = time.monotonic() + remaining
    delay = 2
    while True:
        try:
            return multica('metadata', 'set', issue_id, '--key', key, '--type', 'string', '--value', value,
                           state_timeout=min(30, remaining) if remaining and cap else 30)
        except (OSError, subprocess.TimeoutExpired, MemoryError) as error:
            if (isinstance(error, OSError) and not isinstance(error, (ConnectionError, TimeoutError))
                    and error.errno != errno.ENOMEM):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not cap:
                raise
            time.sleep(min(remaining, cap, delay * random.uniform(0.8, 1.2)))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            delay = min(cap, delay * 2)


def state_key(context):
    key = 'sop.' + context['skill']
    if len(key) > 64:
        raise SOPError('invalid_state_key', public_message='Issue-bound SOP names must be at most 60 characters')
    return key


def read_state(context, phases=None):
    issue = multica('get', context['issue_id'])
    context['issue_id'] = issue['id']
    context['issue_identifier'] = issue.get('identifier') or issue['id']
    os.environ['MULTICA_ISSUE_ID'] = issue['id']
    context['artifact_key'] = next((a.get('artifact_key') for a in issue.get('attachments') or []
                                    if a.get('artifact_revision') and a['filename'] == context['skill'] + '-state.html'), None)
    value = context['saved_state'] = issue['metadata'].get(state_key(context))
    if value is None:
        return {}
    try:
        state = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise SOPError('invalid_state', public_message='Invalid SOP metadata JSON: ' + str(error)) from error
    if (not isinstance(state, dict) or not isinstance(state.get('status'), str) or
            phases is not None and state['status'] not in phases):
        raise SOPError('invalid_state', public_message='SOP metadata must contain a declared status')
    for choice in state.get('output', {}).get('next_step', []):
        if choice.get('command'):
            words = shlex.split(choice['command'])
            runtime = state.get('runtime', [])
            if runtime and words[:len(runtime)] == runtime:
                choice['command'] = shlex.join([*runtime_command(context['skill']), *words[len(runtime):]])
    return state


def save_state(context, state):
    state['runtime'] = runtime_command(context['skill'])
    state['workdir'] = str(Path.cwd())
    try:
        value = json.dumps(state, default=str, allow_nan=False, separators=(',', ':'))
        if value != context.get('saved_state'):
            set_state_metadata(context['issue_id'], state_key(context), value)
            context['saved_state'] = value
    except Exception as error:
        context['state_write_failed'] = True
        message = 'Metadata write timed out' if isinstance(error, subprocess.TimeoutExpired) else str(error)
        raise SOPError('state_write_failed', message,
                       'Inspect the saved SOP metadata and reconcile action effects before retrying; do not repeat a completed action.') from error


def delete_state(context):
    clean_questionnaire(context)
    try:
        multica('metadata', 'delete', context['issue_id'], '--key', state_key(context))
    except Exception as error:
        context['state_write_failed'] = True
        raise SOPError('state_write_failed', str(error),
                       'Inspect the saved SOP metadata and reconcile action effects before retrying; do not repeat a completed action.') from error
    context['state_deleted'] = True


def reply_parent(context):
    explicit = getattr(context.get('args'), 'thread', None)
    if explicit:
        return explicit
    if context['issue_id'] == context.get('native_issue_id'):
        return context.get('native_comment_id')


def read_comment(issue_id, identifier):
    params = {'thread': identifier, 'tail': '30'}
    while True:
        rows, headers = request('/api/issues/' + issue_id + '/comments?' + urlencode(params),
                                with_headers=True)
        row = next((row for row in rows if row['id'] == identifier), None)
        if row is not None:
            return row
        if not headers.get('X-Multica-Next-Before'):
            raise SOPError('missing_questionnaire', public_message='Questionnaire comment not found in its thread')
        params.update(before=headers['X-Multica-Next-Before'], before_id=headers['X-Multica-Next-Before-Id'])


def respondent(context, state):
    """Bind remote commands to the triggering answer, never to the executing agent."""
    agent = context['agent_id']
    task = os.getenv('MULTICA_TASK_ID')
    source = context['native_issue_id']
    if os.getenv('MULTICA_SOP_CALLER_TYPE') == 'member':
        return 'member', None
    if not task or not source:
        return None, None
    runs = request('/api/issues/' + source + '/task-runs?active=true')
    run = next((row for row in runs if row['id'] == task), None)
    if not run or not agent or run['agent_id'] != agent:
        raise SOPError('unauthorized', public_message='Cannot verify the calling agent.')
    if run['kind'] != 'remote_sop':
        return 'agent', agent

    publication = state.get('questionnaire', {})
    question = publication.get('que_comment_id')
    trigger = run.get('trigger_comment_id')
    if (not question or 'args' in publication or publication['status'] != state['status']
            or source != context['issue_id'] or not trigger or trigger != context['native_comment_id']):
        raise SOPError('unauthorized', 'Reply to the current source question.')
    answer = read_comment(source, trigger)
    prefix = '!sop-remote ' + context['skill'] + ' '
    content = answer['content'].strip()
    try:
        payload = json.loads(content[len(prefix):]) if content.startswith(prefix) else None
    except ValueError:
        payload = None
    if (answer['issue_id'] != source or answer.get('parent_id') != question or
            answer.get('author_type') not in ('member', 'agent') or not answer.get('author_id') or
            not isinstance(payload, dict) or payload.get('que_comment_id', question) != question or
            payload.get('args') != context['argv']):
        raise SOPError('unauthorized', public_message='The native answer must match the current source question and command.')
    return answer['author_type'], answer['author_id']


def update_comment(context, row, content):
    content = '/note ' + content.removeprefix('/note').lstrip()
    if row['content'] != content:
        context['external_write_attempted'] = True
        cli('issue', 'comment', 'update', row['id'], '--expected-revision', str(row['revision']),
            '--content-stdin', input=content)
    return content


def update_questionnaire(context, publication, content=None):
    row = read_comment(context['issue_id'], publication['que_comment_id'])
    if content is None:
        header, output = row['content'].split('\n', 1)
        content = header + '\n' + json.dumps({**json.loads(output), 'args': publication['args']}, allow_nan=False)
    return update_comment(context, row, content)


def clean_questionnaire(context):
    publication = context['state'].get('questionnaire', {})
    if publication.get('que_comment_id') and 'args' in publication:
        content = update_questionnaire(context, publication)
        if publication.get('forwarded_comment_id') and not publication.get('answered_comment_id'):
            destination = json.loads(content.removeprefix('/note').lstrip().split('\n', 1)[0].split(' ', 2)[2])
            context['external_write_attempted'] = True
            publication['answered_comment_id'] = comment(destination['issue_id'], content, destination['thread'])['id']
            save_state(context, context['state'])
    context['state'].pop('questionnaire', None)


def render_questionnaire(context, rendered, *, refresh=False):
    """Retry publication from saved state without replaying the entering action."""
    if rendered.get('error'):
        return
    state = context['state']
    publication = state.get('questionnaire', {})
    if publication and ('args' in publication or publication['status'] != state['status']):
        clean_questionnaire(context)
        save_state(context, state)
    delivery = state.get('delivery')
    if delivery is None:
        return
    publication = state.setdefault('questionnaire', {'status': state['status']})
    target = {} if delivery == 'member' else delivery
    issue = target.get('issue_id', context['issue_id'])
    forward = issue != context['issue_id']
    parent = reply_parent(context)
    thread = target.get('thread', parent)
    if not forward:
        parent = thread
    if not publication.get('que_comment_id') and (not parent or not thread):
        raise SOPError('missing_thread', 'Questionnaires require --thread or a triggering comment on the source issue')
    destination = {'issue_id': issue, 'thread': thread}
    answer = '!sop-remote ' + context['skill'] + ' {"args":[...]}'
    command = shlex.join(['multica', 'issue', 'comment', 'add', context['issue_id'],
                          '--parent', publication.get('que_comment_id', '<question-comment-id>'), '--content-file', '<answer-file>'])
    rendered = {**rendered, 'next_step': [
        {**step, 'command': step['command'] + ' --issue ' + shlex.quote(context['issue_id'])}
        for step in rendered.get('next_step', [])], 'how_to_step': (
        'Save ' + answer + ' in a UTF-8 file, then post it with: ' + command + '. '
        'Use the question comment ID for --parent. Replace [...] with the chosen next_step command arguments '
        'after multica sop run ' + context['skill'] +
        ', including --issue ' + context['issue_id'] +
        ' and filling its placeholders; args must be a JSON array of strings.')}
    if refresh or not publication.get('que_comment_id'):
        header = ('/note ' if forward else '') + '!sop-render ' + context['skill'] + ' ' + json.dumps(destination)
        content = header + '\n' + json.dumps(rendered, allow_nan=False)
        if publication.get('que_comment_id'):
            update_questionnaire(context, publication, content)
        else:
            context['external_write_attempted'] = True
            publication['que_comment_id'] = comment(context['issue_id'], content, parent)['id']
        save_state(context, state)
    if forward and not publication.get('forwarded_comment_id'):
        workspace = request('/api/workspaces/' + context['workspace_id'])
        link = '/' + workspace['slug'] + '/issues/' + context['issue_identifier'] + '#comment-' + publication['que_comment_id']
        context['external_write_attempted'] = True
        link = '[Question](' + link + ')'
        instruction = rendered['instruction'].removeprefix(f'You are in SOP state "{state["status"]}". ')
        if re.match(r'\[@[^]]+\]\(mention://agent/[^)]+\)', instruction):
            link = instruction + '\n\n' + link
        publication['forwarded_comment_id'] = comment(issue, link, thread)['id']
        save_state(context, state)
