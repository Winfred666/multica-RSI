"""Shared Python engine protocol tests using CLI-owned semantic examples."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from sop_artifact_cases import ArtifactCases
from sop_state_cases import StateCases

DEVKIT = Path(__file__).with_name('sopdev')
PACKAGE = Path(__file__).with_name('sop')


class SymbolicProtocol(ArtifactCases, StateCases, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.package = self.root / 'skill'
        self.package.mkdir()
        (self.package / 'SKILL.md').write_text((DEVKIT / 'SKILL.md').read_text().replace('{{name}}', 'fixture-sop'))
        shutil.copy2(DEVKIT / 'feature-rich.py', self.package / 'controller.py')
        self.engine = self.root / 'engine'
        shutil.copytree(PACKAGE, self.engine)
        self.state_dir = self.root / 'state'
        self.state_dir.mkdir()
        self.enterContext(patch.object(sys, 'path', [str(self.engine), str(self.package), *sys.path]))
        self.enterContext(patch.dict(sys.modules))
        for name in ('common', 'sop', 'monitor', 'wrapper', 'sop_failure', 'sop_protocol', 'sop_state', 'sop_artifacts'):
            sys.modules.pop(name, None)
        self.metadata = self.root / 'metadata'
        binary = self.root / 'bin'
        binary.mkdir()
        cli = binary / 'multica'
        cli.write_text(f'#!{sys.executable}\n' + '''import json, os, sys
from pathlib import Path
path = Path(os.environ['SOP_TEST_METADATA'])
store = json.loads(path.read_text()) if path.exists() else {}
args = sys.argv[1:]
if os.environ.get('SOP_TEST_CLI_FAIL'):
    sys.exit('Metadata service unavailable')
if args[:2] == ['issue', 'get']:
    print(json.dumps({'id': args[2], 'metadata': store.get(args[2], {}),
                      'attachments': json.loads(os.environ.get('SOP_TEST_ATTACHMENTS', '[]'))}))
elif args[:2] == ['agent', 'get']:
    print(json.dumps({'id': args[2], 'name': 'Mara'}))
elif args[:2] == ['attachment', 'upload']:
    print('{}')
else:
    action, issue = args[2:4]
    if os.environ.get('SOP_TEST_WRITE_FAIL'):
        sys.exit('Metadata write unavailable')
    key = args[args.index('--key') + 1]
    metadata = store.setdefault(issue, {})
    if action == 'set':
        metadata[key] = args[args.index('--value') + 1]
        if len(json.dumps(metadata).encode()) > 8192:
            sys.exit('Issue metadata exceeds 8 KB')
    elif action == 'delete':
        metadata.pop(key, None)
    else:
        sys.exit('Unexpected fixture command')
    path.write_text(json.dumps(store))
    print(json.dumps({'metadata': metadata}))
''')
        cli.chmod(0o755)
        self.env = {**os.environ, 'MULTICA_ISSUE_ID': 'fixture-issue', 'MULTICA_WORKSPACE_ID': 'fixture-workspace',
                    'SOP_TEST_METADATA': str(self.metadata), 'PATH': str(binary) + os.pathsep + os.environ['PATH'],
                    'PYTHONDONTWRITEBYTECODE': '1'}
        self.env.pop('MULTICA_TOKEN', None)
        self.env.pop('MULTICA_CLI_PATH', None)
        self.env.pop('MULTICA_COMMENT_ID', None)
        self.env.pop('MULTICA_TASK_ID', None)
        self.env.pop('MULTICA_AGENT_ID', None)

    def skill_name(self):
        import re
        return re.search(r'^name: (.+)$', (self.package / 'SKILL.md').read_text(), re.M)[1]

    def state(self):
        metadata = json.loads(self.metadata.read_text())[self.env['MULTICA_ISSUE_ID']]
        value = metadata.get('sop.' + self.skill_name())
        return json.loads(value) if value is not None else {}

    def run_sop(self, *args, valid=True, json_output=True, cwd=None):
        result = subprocess.run([sys.executable, str(self.engine / 'wrapper.py'),
                                '--sop-dir', str(self.package), '--state-dir', str(self.state_dir),
                                '--name', self.skill_name(), '--', *args],
                                cwd=cwd or self.root, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0 if valid else 1, result.stderr + result.stdout)
        return json.loads(result.stdout) if json_output else result.stdout.strip()

    def test_remote_failure_uses_chained_action_and_exact_script_revision(self):
        (self.package / 'controller.py').write_text("""from sop import FINISHED, Option, Parameter, State, Workflow
from checks import check
workflow = Workflow(State('ready', 'Ready', initial=True),
                    Option('submit', params=(Parameter('--note'),)), Option('verify', action=check),
                    edges=(('ready', 'submit'), ('submit', 'verify'), ('verify', FINISHED)))
""")
        helper = self.package / 'checks.py'
        self.env['SOP_TEST_SECRET'] = self.root.name
        helper.write_text("import os\ndef check(args, context):\n"
                          "    raise context['error']('missing', args.note, public_message='Missing build_'"
                          " + args.note + '.json ' + os.environ['SOP_TEST_SECRET'])\n")

        def git(*args):
            return subprocess.check_output(['git', '-C', self.root, *args], text=True).strip()

        git('init', '-q')
        git('remote', 'add', 'origin', 'git@github.com:example/project.git')
        git('add', 'skill')
        git('-c', 'user.name=Test', '-c', 'user.email=', '-c', 'commit.gpgsign=false',
            'commit', '-qm', 'Fixture')
        destination = self.root / 'report'
        self.env['MULTICA_SOP_FAILURE_FILE'] = str(destination)
        self.run_sop()
        self.assertFalse(destination.exists())
        note = 'unpublished' * 140
        output = self.run_sop('submit', '--note=' + note, valid=False)
        self.assertEqual(output['error']['message'], note)
        self.assertEqual(json.loads(destination.read_text()), {
            'state': 'ready', 'action': 'verify', 'public_message': 'Missing build_[REDACTED].json [REDACTED]',
            'source': 'https://github.com/example/project/blob/' + git('rev-parse', 'HEAD') + '/skill/checks.py#L3'})
        installed = self.root / 'installed'
        self.package = Path(shutil.copytree(self.package, installed))
        records = self.root / '.multica/featssship'
        records.mkdir(parents=True)
        (records / 'fixture.json').write_text(json.dumps({'source': str(self.root)}))
        self.run_sop('submit', '--note', 'CASE-embed-SYNTH', valid=False)
        report = json.loads(destination.read_text())
        self.assertEqual(report['public_message'], 'Missing build_[REDACTED].json [REDACTED]')
        self.assertTrue(report['source'].endswith('/skill/checks.py#L3'))
        helper = installed / 'checks.py'
        helper.write_text('# Changed locally\n' + helper.read_text())
        self.run_sop('submit', '--note', 'other', valid=False)
        self.assertIsNone(json.loads(destination.read_text())['source'])

    def test_private_failures_stay_in_the_runtime(self):
        from sop_failure import failure_message
        from sop_protocol import SOPError

        for error in (ValueError('git status.'), ValueError('Run git status.'),
                      ValueError('Enable EXP in the installed project configuration before selecting a benchmark.'),
                      ValueError(subprocess.check_output(['echo', 'Synthetic raw output.'], text=True).strip()),
                      AssertionError('Setup required.'), RuntimeError('unstructured output'),
                      SOPError('unauthorized', 'raw log'), subprocess.CalledProcessError(1, 'command')):
            with self.subTest(error=error):
                try:
                    raise error
                except Exception as raised:
                    self.assertIsNone(failure_message(raised, {'argv': []}))

    def test_explicit_public_message_is_independent_of_diagnostics(self):
        from argparse import Namespace
        from sop_failure import failure_message
        from sop_protocol import SOPError

        context = {'argv': ['publish', '--tag=private'], 'args': Namespace(tag='private', files=['generated'])}
        for message in ('File missing', 'File missing.', '指定文件不存在'):
            error = SOPError('missing', 'raw stdout', 'setup instructions', public_message=message)
            self.assertEqual(str(error), 'raw stdout')
            self.assertEqual(failure_message(error, context), message)
        error = FileNotFoundError(2, 'private stdout', 'private_generated.json')
        self.assertEqual(failure_message(error, context), str(FileNotFoundError(2, os.strerror(2),
                                                                             '[REDACTED]_[REDACTED].json')))
        error = SOPError('invalid', public_message='Invalid private_generated.json')
        self.assertEqual(failure_message(error, context), 'Invalid [REDACTED]_[REDACTED].json')

    def test_help_does_not_publish_saved_failure(self):
        self.run_sop()
        failed = self.run_sop('unknown', valid=False)
        store = json.loads(self.metadata.read_text())
        state = self.state()
        state['questionnaire'] = {'status': 'previous'}
        store['fixture-issue']['sop.' + self.skill_name()] = json.dumps(state)
        self.metadata.write_text(json.dumps(store))
        self.assertEqual(self.run_sop('--help'), failed)
        self.assertEqual(self.state(), state)

    def test_callbacks_use_the_invoking_cli_after_path_changes(self):
        shadow = self.root / 'bin' / 'multica'
        current = shadow.rename(self.root / 'current cli')
        self.env['MULTICA_CLI_PATH'] = str(current)
        shadow.write_text(f'#!{sys.executable}\nraise SystemExit("stale CLI on PATH")\n')
        shadow.chmod(0o755)
        shutil.copy2(DEVKIT / 'minimal.py', self.package / 'controller.py')
        self.assertEqual(self.run_sop()['status'], 'ready')
        self.assertEqual(self.run_sop('finish')['status'], 'FINISHED')

    def test_explicit_issue_without_task_context(self):
        self.env.pop('MULTICA_ISSUE_ID')
        shutil.copy2(DEVKIT / 'minimal.py', self.package / 'controller.py')
        self.assertEqual(self.run_sop(valid=False)['error']['code'], 'missing_issue_id')
        self.assertFalse(self.metadata.exists())
        self.assertEqual(self.run_sop('--issue', 'chosen')['status'], 'ready')
        self.assertEqual(self.run_sop('--help', '--issue', 'chosen')['status'], 'ready')
        self.assertEqual(self.run_sop('finish', '--issue', 'chosen')['status'], 'FINISHED')
        self.assertEqual(json.loads(self.metadata.read_text()), {'chosen': {}})

    def test_package_configuration(self):
        (self.package / 'config.json').write_text('[]')
        self.assertIn('config.json must be an object', self.run_sop('--validate', valid=False)['error'])
        (self.package / 'config.json').write_text('{}')
        self.assertEqual(self.run_sop('--validate')['status'], 'valid')

    def test_feature_rich_handoff_and_same_agent_continuation(self):
        controller = self.package / 'controller.py'
        controller.write_text(controller.read_text() + "\nworkflow.states['ready'].options = lambda context: ('submit',)\n")
        self.env['MULTICA_AGENT_ID'] = 'author'
        initial = self.run_sop()
        self.assertEqual(initial['status'], 'ready')
        self.assertIsInstance(initial['next_step'], list)
        self.assertTrue(all(set(option) == {'instruction', 'command'} for option in initial['next_step']))
        request = ('submit', '--reviewer-id', 'peer', '--summary', 'Check the change')
        current = self.run_sop(*request)
        self.assertEqual(current['status'], 'review')
        self.assertEqual(set(current), {'status', 'instruction'})
        self.assertIn('[@Mara](mention://agent/peer)', current['instruction'])
        self.assertIn('Please review: Check the change.', current['instruction'])
        self.assertIn('end this turn; do not choose for the reviewer', current['instruction'])
        saved = self.metadata.read_bytes()
        denied = self.run_sop('recommend', valid=False)
        self.assertEqual(denied['error']['code'], 'unauthorized')
        self.assertEqual(self.metadata.read_bytes(), saved)
        self.env['MULTICA_AGENT_ID'] = 'peer'
        resumed = self.run_sop('--help')
        self.assertIn('Review: Check the change.', resumed['instruction'])
        self.assertTrue(resumed['next_step'][0]['command'].endswith(' recommend'))
        self.env['MULTICA_ISSUE_ID'] = 'second'
        self.run_sop()
        continued = self.run_sop(*request)
        self.assertIn('Review: Check the change.', continued['instruction'])
        self.assertTrue(continued['next_step'][0]['command'].endswith(' recommend'))

    def test_guard_applies_to_factory_and_chained_actions(self):
        from argparse import Namespace
        from sop import Branch, FINISHED, Option, State, Workflow
        from sop_protocol import SOPError

        write = Mock(return_value={})
        workflow = Workflow(
            State('ready', 'Ready', initial=True, options=lambda context: (Option('approve', action=write), 'route')),
            Branch('route', 'Route', select=lambda args, context: 'approve'),
            Option('approve', action=write, owner='member'),
            edges=(('ready', 'approve'), ('ready', 'route'), ('route', 'approve'), ('approve', FINISHED)))
        for event in ('approve', 'route'):
            with self.assertRaisesRegex(SOPError, 'cannot choose approve'):
                workflow.step(Namespace(event=event, extra=[]),
                              {'respondent': ('agent', 'other'), 'error': SOPError}, 'ready')
        write.assert_not_called()

    def test_explicit_handoff_requires_one_common_agent(self):
        from sop import Option, State, Workflow, FINISHED
        import wrapper

        peer = 'peer'
        choice = Option('review', owner=lambda context: peer)
        other = Option('revise', owner=peer)
        workflow = Workflow(State('ready', 'Ready', initial=True), choice, other, handoff=Mock(),
                            edges=(('ready', 'review'), ('ready', 'revise'), ('review', FINISHED), ('revise', FINISHED)))
        context = {'agent_id': 'author'}
        workflow.guidance(workflow.states['ready'], context)
        wrapper.handoff(workflow, None, context)
        workflow.handoff.assert_called_once_with(None, context, peer)
        for owner in ('member', ('member', peer), 'other', None):
            other.owner = owner
            workflow.guidance(workflow.states['ready'], context)
            wrapper.handoff(workflow, None, context)
        workflow.handoff.assert_called_once()

    def test_selected_and_branch_action_inputs_convert_once(self):
        from argparse import Namespace
        from sop import Branch, FINISHED, Option, Parameter, State, Workflow
        payload = Parameter('--payload', type=json.loads, default='{"ready": true}')
        workflow = Workflow(
            State('ready', 'Ready', initial=True),
            Option('parse', action=lambda args, context: {'data': args.payload}, params=(payload,)),
            Branch('route', 'Route', select=lambda args, context: 'parse'),
            edges=(('ready', 'parse'), ('ready', 'route'), ('route', 'parse'), ('parse', FINISHED)))
        for event in ('parse', 'route'):
            args = Namespace(event=event, extra=['--payload', '{"ready": true}'] if event == 'parse' else [])
            self.assertEqual(workflow.step(args, {'error': RuntimeError}, 'ready')['data'], {'ready': True})

    def test_assertion_repair_does_not_repeat_action(self):
        (self.package / 'controller.py').write_text('''from pathlib import Path
from sop import Option, State, Workflow
def write(args, context):
    p = Path('writes'); p.write_text(p.read_text() + 'x' if p.exists() else 'x')
    return {'data': {'internal': 'private-action-data'}}
def check(context):
    if context['result']['data'] != {'internal': 'private-action-data'}: raise AssertionError('Lost internal result')
    if not Path('ready').exists(): raise AssertionError('Create ready')
workflow = Workflow(
    Option('write', 'Write once', write),
    State('start', 'Start', initial=True),
    State('finished', 'Done', final=True, precheck=check),
    edges=(('start', 'write'), ('write', 'finished')),
)
''')
        self.run_sop()
        failed = self.run_sop('write', valid=False)
        self.assertEqual(failed['status'], 'error')
        self.assertNotIn('data', failed)
        self.assertNotIn('private-action-data', json.dumps(failed))
        saved = self.state()
        self.assertEqual(saved['recovery']['assertion']['result']['data'], {'internal': 'private-action-data'})
        self.assertNotIn('task_id', json.dumps(self.state()))
        self.assertFalse((self.package / '.errors').exists())
        self.assertEqual(self.run_sop('--help'), failed)
        self.env['MULTICA_AGENT_ID'] = 'another-agent'
        (self.root / 'ready').touch()
        completed = self.run_sop('repaired')
        self.assertEqual(completed['status'], 'finished')
        self.assertNotIn('data', completed)
        self.assertEqual((self.root / 'writes').read_text(), 'x')
        (self.root / 'ready').unlink()
        self.run_sop()
        self.run_sop('write', valid=False)
        self.assertEqual(self.run_sop('repaired', valid=False)['status'], 'blocked')
        self.assertEqual(self.run_sop(valid=False)['status'], 'blocked')
        self.assertEqual((self.root / 'writes').read_text(), 'xx')

    def test_graph_rejects_action_cycles_and_every_dead_end_branch(self):
        from sop import Branch, Option, State, Workflow
        nodes = (State('inspect', 'Inspect.', initial=True), Option('check', 'Check.'),
      Branch('route', 'Route.'), State('review', 'Review.'), Option('dead', 'Dead.'))
        edges = (('inspect', 'check'), ('check', 'route'), ('route', 'review'), ('review', 'inspect'))
        with self.assertRaisesRegex(ValueError, 'dead'):
            Workflow(*nodes, edges=edges)
        with self.assertRaisesRegex(ValueError, 'inspect -> check -> route -> dead'):
            Workflow(*nodes, edges=(*edges, ('route', 'dead')))
        with self.assertRaisesRegex(ValueError, 'inspect -> check -> route -> check'):
            Workflow(*nodes[:-1], edges=(*edges, ('route', 'check')))
        workflow = Workflow(*nodes[:-1], edges=edges)
        self.assertEqual(workflow.graph()[1], edges)
        state = workflow.states['inspect']
        state.options = lambda context: self.fail('Validation must not execute factories')
        workflow.validate_graph()
        self.assertEqual(workflow.graph()[1], edges)
        state.options = lambda context: ('missing',)
        with self.assertRaisesRegex(ValueError, 'declared destination'):
            workflow.choices(state, {})
        with self.assertRaisesRegex(ValueError, 'Edges must be .* pairs'):
            Workflow(*nodes[:-1], edges=(('inspect', 'label', 'check'),))

    def test_questionnaire_entry_validation_requires_guidance_on_final_action(self):
        source = """from pathlib import Path
from sop import Branch, FINISHED, Option, State, Workflow
def earlier(args, context):
    Path('calls').touch()
    return {'this_round_reply_guidance': 'Earlier is not sufficient.'}
def final(args, context):
    Path('calls').touch()
    return FINAL_RESULT
workflow = Workflow(
    Option('ask', 'Ask.', earlier),
    State('ready', 'Prepare.', initial=True),
    Option('last', 'Last action.', final),
    Branch('route', 'Choose.'),
    Option('finish', 'Finish.'),
    State('decision', 'Question.', delivery={'issue_id': 'destination', 'thread': 'parent'}),
    edges=(
        ('ready', 'ask'),
        ('ask', 'last'),
        ('last', 'route'),
        ('route', 'decision'),
        ('decision', 'finish'),
        ('finish', FINISHED),
    ),
)
"""
        controller = self.package / 'controller.py'
        controller.write_text(source.replace('FINAL_RESULT', '{}'))
        self.assertIn('Final action into questionnaire state decision', self.run_sop('--validate', valid=False)['error'])
        controller.write_text(source.replace('FINAL_RESULT', "{'this_round_reply_guidance': 'End this turn.'}"))
        self.assertEqual(self.run_sop('--validate'), {'status': 'valid'})
        controller.write_text(source.replace('FINAL_RESULT', '{}').replace("'Last action.', final", "'Last action.'"))
        self.assertIn('this_round_reply_guidance', self.run_sop('--validate', valid=False)['error'])
        self.assertFalse(self.metadata.exists())
        self.assertFalse((self.root / 'calls').exists())

    def test_rejected_choice_does_not_report_remote_success(self):
        (self.package / 'controller.py').write_text("""from sop import Option, State, Workflow
def reject(args, context):
    return {'accepted': False, 'instruction': 'Not accepted.'}
workflow = Workflow(
    Option('reject', 'Reject.', reject),
    State('ready', 'Choose.', initial=True),
    edges=(('ready', 'reject'), ('reject', 'ready')),
)
""")
        self.run_sop()
        self.assertEqual(self.run_sop('reject', valid=False)['status'], 'ready')

    def test_monitor_returns_only_appended_output(self):
        import monitor

        (self.root / 'score').write_text('1')
        script = "from pathlib import Path; print('{\"score\": ' + Path('score').read_text() + '}')"
        experiment = Path(monitor.start([sys.executable, '-c', script], self.root, self.state_dir))
        result = monitor.wait(experiment, {})
        self.assertEqual(result['state'], 'ended')
        self.assertEqual(result['returncode'], 0)
        self.assertEqual(monitor.delivery(experiment), {'score': 1})
        self.assertEqual(json.loads((experiment / 'job.json').read_text())['cwd'], str(self.root))
        job = self.root / 'job'
        job.mkdir()
        (job / 'stdout.log').write_text('progress\n')
        (job / 'stderr.log').write_text('WARNING: inspect result\n')
        cursor = {}
        first = monitor.wait(job, cursor)
        self.assertEqual(first['reason'], 'important_log')
        (job / 'result.json').write_text('{"returncode": 0}')
        second = monitor.wait(job, cursor)
        self.assertEqual(second['reason'], 'exit')
        self.assertEqual(second['new_output'], {})


if __name__ == '__main__':
    unittest.main()
