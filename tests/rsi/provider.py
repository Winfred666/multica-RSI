#!/usr/bin/env python3
"""Minimal stream-json provider. All decisions run in the real CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

if '--output-format' not in sys.argv:
    print('2.1.206 (Claude Code)')
    sys.exit()


def emit(**message):
    print(json.dumps(message), flush=True)


frame = json.loads(input())
if frame['type'] == 'control_request':
    emit(type='control_response', response={'subtype': 'success', 'request_id': frame['request_id'], 'response': {}})
    frame = json.loads(input())
emit(type='command_lifecycle', command_uuid=frame.get('uuid'), state='started')
emit(type='system', subtype='init')
root = Path(__file__).resolve().parents[1]
issue = os.environ['MULTICA_ISSUE_ID']
with (root / 'launches').open('a') as log:
    print(issue, file=log)
fixture = json.loads((root / 'fixture.json').read_text())
workflow = 'multica-featssship-develop-review' if issue == fixture.get('feature') else 'review'
repo = root / 'repo' / '.git' / 'featsship' / issue if issue == fixture.get('feature') else root


def step(*args):
    result = subprocess.run(['multica', 'sop', 'run', workflow, *args], cwd=repo,
                            text=True, capture_output=True)
    with (root / 'steps.log').open('a') as log:
        print(result.stdout, result.stderr, file=log)
    result.check_returncode()
    return json.loads(result.stdout)['status']


reply = ''
usage = {}
if issue == fixture.get('worker'):
    source = fixture['source']
    data = json.loads(subprocess.check_output(['multica', 'issue', 'get', source, '--output', 'json']))
    question = json.loads(data['metadata']['sop.review'])['questionnaire']['que_comment_id']
    answer = {'args': ['candidate_ready', '--issue', source], 'que_comment_id': question}
    submission = subprocess.check_output(['multica', 'issue', 'comment', 'add', source, '--parent', question,
                                          '--content', '!sop-remote review ' + json.dumps(answer), '--output', 'json'])
    (root / 'submission.json').write_bytes(submission)
    while not (root / 'remote-completed').exists():
        time.sleep(.1)
    reply = 'Candidate submitted'
    usage = {'claude-sonnet-4-6': {'inputTokens': 100_000, 'outputTokens': 10_000}}
elif issue == fixture.get('feature'):
    if os.environ['MULTICA_AGENT_ID'] == fixture['reviewer']:
        if step() == 'review':
            step('approve', '--finding', 'Verified demo')
    elif 'Exercise feature' in json.dumps(frame) and step() == 'develop':
        step('submit', '--summary', 'Update demo', '--changes', '{"demo":"Change demo"}')
elif 'Open gate' in json.dumps(frame):
    assert step() == 'ready'
    assert step('submit') == 'decision'
else:
    reply = 'Fixture direct reply'
emit(type='result', subtype='success', result=reply, is_error=False, session_id=str(uuid.uuid4()), usage={}, modelUsage=usage)
emit(type='command_lifecycle', command_uuid=frame.get('uuid'), state='completed')
