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

    def test_delivery_and_owner_declarations(self):
        from sop import Option, State, owner_ids

        for extra in ('content', 'attachment_id', 'id', 'name'):
            with self.assertRaises(ValueError):
                State('review', 'Review', delivery={'issue_id': 'target', 'thread': 'parent', extra: 'value'})
        for owner in ({'id': 'peer'}, ['member', 'peer'], {'member', 'peer'}, (), ('peer',)):
            with self.assertRaises(ValueError):
                Option('approve', owner=owner)
            with self.assertRaises(ValueError):
                owner_ids(lambda context: owner, {})
        self.assertEqual(owner_ids(lambda context: ('member', 'peer'), {}), ('member', 'peer'))

    def test_forwarded_agent_request_triggers_only_on_destination(self):
        import sop_state

        target = {'issue_id': 'destination', 'thread': 'dispatch'}
        context = {'issue_id': 'source', 'issue_identifier': 'LAB-12', 'workspace_id': 'lab',
                   'native_issue_id': 'source', 'native_comment_id': 'parent',
                   'state': {'status': 'review', 'delivery': target}, 'skill': 'review'}
        message = '[@Reviewer](mention://agent/peer) Submit the candidate'
        with (patch.object(sop_state, 'comment', return_value={'id': 'question'}) as post,
              patch.object(sop_state, 'save_state'), patch.object(sop_state, 'request', return_value={'slug': 'lab'})):
            for _ in range(2):
                sop_state.render_questionnaire(context, {'instruction': 'You are in SOP state "review". ' + message})
            self.assertEqual(post.call_count, 2)
            self.assertTrue(post.call_args_list[0].args[1].startswith('/note !sop-render review '))
            post.assert_called_with('destination', message + '\n\n[Question](/lab/issues/LAB-12#comment-question)', 'dispatch')

    def test_direct_and_forwarded_decisions_use_the_respondent(self):
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        import sop_state
        import wrapper

        wrapper.ROOT, wrapper.STATE_DIR, wrapper.SOP_NAME = self.package, self.state_dir, self.skill_name()
        controller = wrapper.load_controller()
        workflow = controller.workflow
        source = self.env['MULTICA_ISSUE_ID']
        target = {'issue_id': 'destination', 'thread': 'dispatch'}
        run = {'id': 'task', 'agent_id': 'peer', 'trigger_comment_id': 'answer'}
        answer = {'id': 'answer', 'issue_id': source, 'parent_id': 'question', 'author_type': 'agent'}
        state = {'status': 'decision', 'reviewer_id': 'peer', 'summary': 'Draft', 'attachment_id': 'report'}

        def request(path):
            if path == '/api/workspaces/fixture-workspace':
                return {'slug': 'lab'}
            self.assertEqual(path, '/api/issues/fixture-issue/task-runs?active=true')
            return [run]

        def step(*args, allowed=True):
            with patch('sys.stdout', new_callable=io.StringIO) as output:
                code = wrapper.main(list(args))
            self.assertEqual(code, 0 if allowed else 1, output.getvalue())
            data = json.loads(output.getvalue())
            if not allowed:
                self.assertEqual(data['error']['code'], 'unauthorized')
            return data['status']

        for forwarded in (False, True):
            for action, status in (('rework', 'ready'), ('approve', 'FINISHED')):
                with (self.subTest(forwarded=forwarded, action=action),
                      patch.dict(os.environ, MULTICA_TASK_ID='task', MULTICA_SOP_CALLER_TYPE='agent',
                                 MULTICA_AGENT_ID='peer', MULTICA_COMMENT_ID='answer'),
                      patch.object(wrapper, 'load_controller', return_value=controller),
                      patch.object(wrapper, 'publish_artifacts'),
                      patch.object(sop_state, 'request', side_effect=request),
                      patch.object(sop_state, 'read_comment', return_value=answer) as read,
                      patch.object(sop_state, 'comment', return_value={'id': 'question'}) as post,
                      patch.object(sop_state, 'update_questionnaire') as update):
                    callback = workflow.options[action].action = Mock(return_value={})
                    workflow.states['decision'].delivery = (lambda context: target) if forwarded else 'member'
                    self.metadata.write_text(json.dumps({source: {'sop.fixture-sop': json.dumps(state)}}))
                    step('--thread', 'parent')
                    self.assertEqual(step(), 'decision')
                    self.assertEqual(post.call_count, 2 if forwarded else 1)
                    issue, question, parent = post.call_args_list[0].args
                    self.assertEqual((issue, parent), (source, 'parent'))
                    header, body = question.split('\n', 1)
                    self.assertEqual(set(json.loads(header[header.index('{'):])), {'issue_id', 'thread'})
                    self.assertEqual(json.loads(body)['instruction'], 'You are in SOP state "decision". Draft')
                    self.assertEqual(json.loads(body)['attachment_id'], 'report')
                    self.assertEqual(self.state()['output']['attachment_id'], 'report')
                    if forwarded:
                        post.assert_called_with('destination', '[Question](/lab/issues/fixture-issue#comment-question)', 'dispatch')
                    post.reset_mock()
                    update.return_value = question
                    saved = self.metadata.read_bytes()
                    args = [action, '--issue', source]
                    answer.update(author_id='other', author_type='agent', content='!sop-remote fixture-sop ' +
                                  json.dumps({'args': args, 'que_comment_id': 'question'}))
                    run['kind'] = 'remote_sop' if forwarded else 'direct'
                    if not forwarded:
                        run['agent_id'] = os.environ['MULTICA_AGENT_ID'] = 'other'
                    step(*args, allowed=False)
                    self.assertEqual(self.metadata.read_bytes(), saved)
                    callback.assert_not_called()
                    update.assert_not_called()
                    post.assert_not_called()
                    run['agent_id'] = os.environ['MULTICA_AGENT_ID'] = answer['author_id'] = 'peer'
                    if action == 'approve':
                        step(*args, allowed=False)
                        answer.update(author_type='member', author_id='member-id')
                        if not forwarded:
                            os.environ.pop('MULTICA_TASK_ID')
                            os.environ.pop('MULTICA_AGENT_ID')
                            os.environ.pop('MULTICA_COMMENT_ID')
                            os.environ['MULTICA_SOP_CALLER_TYPE'] = 'member'
                    self.assertEqual(step(*args), status)
                    callback.assert_called_once()
                    self.assertNotIn('questionnaire', self.state())
                    if forwarded:
                        read.assert_called_with(source, 'answer')
                        post.assert_called_once_with('destination', question, 'dispatch')

    def test_remote_command_must_match_current_native_reply(self):
        import sop_state

        context = {'issue_id': 'source', 'native_issue_id': 'source', 'native_comment_id': 'answer',
                   'agent_id': 'daemon', 'skill': 'review', 'argv': ['approve', '--reason', 'ok']}
        state = {'status': 'decision', 'questionnaire': {'status': 'decision', 'que_comment_id': 'question'}}
        run = {'id': 'task', 'agent_id': 'daemon', 'kind': 'remote_sop', 'trigger_comment_id': 'answer'}
        command = '!sop-remote review {"args":["approve","--reason","ok"],"que_comment_id":"question"}'
        answer = {'issue_id': 'source', 'parent_id': 'question', 'author_type': 'member', 'author_id': 'm',
                  'content': command}
        with (patch.dict(os.environ, MULTICA_TASK_ID='task', MULTICA_SOP_CALLER_TYPE='agent'),
              patch.object(sop_state, 'request', return_value=[run]),
              patch.object(sop_state, 'read_comment') as read):
            for change in ({'parent_id': 'old'}, {'issue_id': 'destination'}, {'author_type': 'system'},
                           {'content': command.replace('question', 'previous')},
                           {'content': command.replace('ok', 'edited')},
                           {'content': command.replace('review', 'different')},
                           {'content': '!sop-remote review {'}, {'content': 'edited away'}):
                read.return_value = {**answer, **change}
                with self.subTest(change=change), self.assertRaises(sop_state.SOPError):
                    sop_state.respondent(context, state)
            read.return_value = answer
            self.assertEqual(sop_state.respondent(context, state), ('member', 'm'))
            run['kind'] = 'direct'
            self.assertEqual(sop_state.respondent(context, state), ('agent', 'daemon'))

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
        self.assertEqual(self.run_sop('submit', '--reviewer-id', 'peer',
                                      '--summary', 'Check it', valid=False)['error']['code'], 'state_write_failed')
        self.assertEqual(self.run_sop('quit', valid=False)['error']['code'], 'state_write_failed')
        self.assertEqual(self.metadata.read_bytes(), saved)
        self.env.pop('SOP_TEST_WRITE_FAIL')
        store = json.loads(saved)
        store['fixture-issue']['sop.fixture-sop'] = '{broken'
        self.metadata.write_text(json.dumps(store))
        self.assertEqual(self.run_sop(valid=False)['error']['code'], 'invalid_state')
        self.assertEqual(json.loads(self.metadata.read_text()), store)
