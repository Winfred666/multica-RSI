"""Issue state, forwarded questions and approval persistence cases."""

import io
import json
import os
import shutil
import subprocess
from unittest.mock import Mock, patch


class StateCases:
    def test_help_shows_body_without_starting_then_replays_same_state_output(self):
        body = (self.package / 'SKILL.md').read_text().split('---', 2)[2].strip()
        self.assertEqual(self.run_sop('--help', json_output=False), body)
        self.assertFalse((self.package / '.state').exists())
        (self.package / 'controller.py').write_text('''from pathlib import Path
from sop import Option, State, Workflow
def observe(context):
    p = Path('observations')
    p.write_text(p.read_text() + 'x' if p.exists() else 'x')
    return {'instruction': 'Output: ' + p.read_text(), 'data': {'internal': 'private-view-data'}}
workflow = Workflow(
    Option('refresh', 'Refresh output'),
    State('start', 'Start', initial=True, view=observe),
    State('done', 'Done', final=True),
    edges=(('start', 'refresh'), ('refresh', 'start'), ('start', 'done')),
)
''')
        initial = self.run_sop()
        self.assertEqual(set(self.state()), {'status', 'output', 'runtime', 'workdir'})
        updated = self.run_sop('refresh')
        self.assertNotEqual(initial['instruction'], updated['instruction'])
        self.assertNotIn('data', updated)
        path = self.metadata
        saved = path.read_bytes()
        self.assertEqual(self.run_sop('--help'), updated)
        self.assertEqual((self.root / 'observations').read_text(), 'xx')
        self.assertEqual(path.read_bytes(), saved)
        store = json.loads(saved)
        state = self.state()
        state['output']['instruction'] = 'Updated directly in issue metadata'
        store['fixture-issue']['sop.' + self.skill_name()] = json.dumps(state)
        path.write_text(json.dumps(store))
        self.assertEqual(self.run_sop('--help'), state['output'])
        self.assertEqual((self.root / 'observations').read_text(), 'xx')
        self.assertEqual(set(self.state()), {'status', 'output', 'runtime', 'workdir'})
        self.run_sop('done')
        self.assertFalse(self.state())
        self.assertEqual(self.run_sop('--help', json_output=False), body)
        self.assertFalse(self.state())
        self.assertFalse((self.package / '.state').exists())

    def test_human_gate_instructions_and_forward_link(self):
        import sop_state

        owner = {'issue_id': 'source', 'thread': 'parent', 'id': '', 'content': '/note Check the budget.',
                 'attachment_id': 'budget'}
        context = {'issue_id': 'source', 'issue_identifier': 'LAB-12', 'workspace_id': 'lab',
                   'native_issue_id': 'source', 'native_comment_id': 'parent',
                   'state': {'status': 'review', 'owner': owner}, 'skill': 'review'}
        with patch.object(sop_state, 'comment', return_value={'id': 'question'}) as post, \
                patch.object(sop_state, 'save_state'), patch.object(sop_state, 'request', return_value={'slug': 'lab'}):
            sop_state.render_addressed_state(context, {'instruction': 'Choose.'})
            header, body = post.call_args.args[1].split('\n', 1)
            self.assertTrue(header.startswith('!sop-render review '))
            self.assertEqual(json.loads(body)['instruction'], 'Check the budget.\n\nChoose.')
            self.assertEqual(json.loads(body)['attachment_id'], 'budget')
            owner['issue_id'] = 'destination'
            context['state'].pop('questionnaire')
            sop_state.render_addressed_state(context, {'instruction': 'Choose.'})
            self.assertEqual(json.loads(post.call_args_list[-2].args[1].split('\n', 1)[1])['attachment_id'], 'budget')
            post.assert_called_with('destination', '/note Check the budget.\n\n[Question](/lab/issues/LAB-12#comment-question)', 'parent')

    def test_issue_sop_isolation_handoff_and_quit(self):
        initial = self.run_sop()
        store = json.loads(self.metadata.read_text())
        store['fixture-issue']['unrelated'] = 'preserve'
        self.metadata.write_text(json.dumps(store))
        other = self.root / 'other-machine' / 'skill'
        shutil.copytree(self.package, other)
        self.package = other
        self.env['MULTICA_AGENT_ID'] = 'receiving-agent'
        replay = self.run_sop('--help')
        self.assertEqual(replay['status'], initial['status'])
        self.assertTrue(replay['next_step'][0]['command'].startswith('multica sop run fixture-sop '))
        self.assertNotIn(str(self.root / 'skill'), replay['next_step'][0]['command'])
        controller = self.package / 'controller.py'
        source = controller.read_text()
        controller.write_text('raise RuntimeError("must not load")\n')
        saved = self.metadata.read_bytes()
        self.assertEqual(self.run_sop('--help'), replay)
        self.assertEqual(self.metadata.read_bytes(), saved)
        controller.write_text(source)
        self.assertEqual(self.run_sop()['status'], initial['status'])
        skill = self.package / 'SKILL.md'
        original = skill.read_text()
        skill.write_text(original.replace('fixture-sop', 'other-sop'))
        self.run_sop()
        metadata = json.loads(self.metadata.read_text())['fixture-issue']
        self.assertIn('sop.other-sop', metadata)
        self.assertIn('sop.fixture-sop', metadata)
        skill.write_text(original)
        self.env['MULTICA_ISSUE_ID'] = 'another-issue'
        body = skill.read_text().split('---', 2)[2].strip()
        self.assertEqual(self.run_sop('--help', json_output=False), body)
        self.run_sop()
        self.run_sop('quit', valid=False)
        self.assertFalse(self.state())
        self.env['MULTICA_ISSUE_ID'] = 'fixture-issue'
        self.run_sop('quit', valid=False)
        metadata = json.loads(self.metadata.read_text())['fixture-issue']
        self.assertEqual(metadata['unrelated'], 'preserve')
        self.assertIn('sop.other-sop', metadata)
        self.assertNotIn('sop.fixture-sop', metadata)
        self.assertFalse(list(self.root.rglob('.state')))
        self.assertFalse(list(self.root.rglob('.errors')))

    def test_approval_retries_only_the_answer_save(self):
        import sop_state
        import wrapper
        from sop import Option, State, Workflow

        for event, target in (('rework', 'develop'), ('final_approve', 'done')):
            for outcome in ('recover', 'exhaust', 'timeout', 'permanent'):
                with self.subTest(event=event, outcome=outcome):
                    action = Mock(return_value={})
                    workflow = Workflow(
                        State('manual_approve', 'Choose.', initial=True), Option(event, event, action),
                        State(target, target), edges=(('manual_approve', event), (event, target)))
                    state = {'status': 'manual_approve', 'questionnaire': {
                        'status': 'manual_approve', 'que_comment_id': 'question', 'forwarded_comment_id': 'forward'}}
                    attempts, sleeps = [], []

                    def run(command, **kwargs):
                        self.assertEqual(command[1:4], ['issue', 'metadata', 'set'])
                        value = json.loads(command[command.index('--value') + 1])
                        if value.get('questionnaire', {}).get('answered_comment_id'):
                            attempts.append(command)
                            if outcome == 'timeout':
                                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
                            if outcome == 'permanent':
                                return subprocess.CompletedProcess(command, 1, '', 'HTTP 409: conflict after TLS timeout')
                            if outcome == 'exhaust' or len(attempts) <= 2:
                                return subprocess.CompletedProcess(command, 2, '', 'TLS handshake timed out')
                        return subprocess.CompletedProcess(command, 0, '{}', '')

                    with (patch.dict(os.environ, self.env, clear=True),
                          patch.object(wrapper, 'load_controller', return_value=Mock(workflow=workflow, SOP_NAME='fixture')),
                          patch.object(wrapper, 'read_state', return_value=state),
                          patch.object(wrapper, 'publish_artifacts'),
                          patch.object(sop_state, 'update_questionnaire', return_value='!sop-render fixture {"issue_id":"main","thread":"root"}'),
                          patch.object(sop_state, 'read_comment', return_value={'content': '/note Link'}),
                          patch.object(sop_state, 'comment', return_value={'id': 'answer'}) as post,
                          patch.object(subprocess, 'run', side_effect=run),
                          patch('time.monotonic', side_effect=lambda: sum(sleeps)),
                          patch('time.sleep', side_effect=sleeps.append),
                          patch('random.uniform', return_value=1),
                          patch('sys.stdout', new_callable=io.StringIO) as output):
                        os.environ.pop('FEATSSSHIP_NET_RETRY_SECONDS', None)
                        os.environ.pop('FEATSSSHIP_NET_RETRY_MAX_SLEEP', None)
                        if outcome == 'timeout':
                            os.environ['FEATSSSHIP_NET_RETRY_SECONDS'] = '4'
                        result = wrapper.main([event])
                    action.assert_called_once()
                    post.assert_called_once()
                    self.assertEqual(attempts, [attempts[0]] * len(attempts))
                    saved = json.loads(attempts[0][attempts[0].index('--value') + 1])
                    self.assertEqual(saved['status'], target)
                    self.assertEqual(saved['questionnaire']['args'], [event])
                    if outcome == 'recover':
                        self.assertEqual(result, 0, output.getvalue())
                        self.assertEqual(sleeps, [2, 4])
                        self.assertNotIn('questionnaire', state)
                    else:
                        failure = json.loads(output.getvalue())
                        self.assertEqual(failure['error']['code'], 'state_write_failed')
                        self.assertNotIn('answered_comment_id', failure['error']['message'])
                        self.assertIn('do not repeat a completed action', failure['instruction'])
                        self.assertEqual(sum(sleeps), {'exhaust': 3600, 'timeout': 4, 'permanent': 0}[outcome])
                        self.assertLessEqual(max(sleeps, default=0), 300)
                        self.assertEqual(len(attempts), len(sleeps) or 1)

    def test_metadata_failures_preserve_saved_state(self):
        self.run_sop()
        saved = self.metadata.read_bytes()
        self.env['SOP_TEST_CLI_FAIL'] = '1'
        self.assertEqual(self.run_sop('--help', valid=False)['error']['code'], 'cli_error')
        self.assertEqual(self.run_sop(valid=False)['error']['code'], 'cli_error')
        self.env.pop('SOP_TEST_CLI_FAIL')
        self.env['SOP_TEST_WRITE_FAIL'] = '1'
        self.assertEqual(self.run_sop('submit', '--reviewer-id', 'peer', '--reviewer-name', 'Peer',
                                      '--summary', 'Check it', valid=False)['error']['code'], 'state_write_failed')
        self.assertEqual(self.run_sop('quit', valid=False)['error']['code'], 'state_write_failed')
        self.assertEqual(self.metadata.read_bytes(), saved)
        self.env.pop('SOP_TEST_WRITE_FAIL')
        store = json.loads(saved)
        store['fixture-issue']['sop.fixture-sop'] = '{broken'
        self.metadata.write_text(json.dumps(store))
        self.assertEqual(self.run_sop(valid=False)['error']['code'], 'invalid_state')
        self.assertEqual(json.loads(self.metadata.read_text()), store)
