"""SOP diagram, dependency and artifact publication cases."""

import io
import json
import os
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET
from unittest.mock import patch


class ArtifactCases:
    def test_diagram_follows_handoff_and_same_phase_resume_without_debug(self):
        with patch.dict(os.environ, self.env, clear=True):
            import common
            import sop_artifacts
            import sop_state
            import wrapper

            wrapper.ROOT, wrapper.STATE_DIR, wrapper.SOP_NAME = self.package, self.state_dir, self.skill_name()
            diagrams = []

            def upload(*args):
                if args == ('agent', 'get', 'peer'):
                    return {'name': 'A & B'}
                diagrams.append((args, Path(args[2]).read_text()))

            def runs(path):
                return [{'kind': 'direct', 'id': os.environ['MULTICA_TASK_ID'], 'agent_id': os.environ['MULTICA_AGENT_ID']}]

            with (patch.object(common, 'cli', side_effect=upload), patch('sys.stdout', new=io.StringIO()),
                  patch.object(sop_state, 'request', side_effect=runs),
                  patch.object(sop_state, 'comment', return_value={'id': 'question'}),
                  patch.object(sop_state, 'update_questionnaire')):
                os.environ.update(MULTICA_AGENT_ID='author', MULTICA_TASK_ID='first', MULTICA_SOP_CALLER_TYPE='agent')
                self.assertEqual(wrapper.main([]), 0)
                self.assertEqual(wrapper.main(['submit', '--reviewer-id', 'peer', '--summary', 'Review draft',
                                               '--attachment-id', 'draft-id']), 0)
                os.environ.update(MULTICA_AGENT_ID='peer', MULTICA_TASK_ID='second')
                self.assertEqual(wrapper.main(['--issue', 'fixture-issue']), 0)
                key = diagrams[-1][0][-1]
                os.environ['SOP_TEST_ATTACHMENTS'] = json.dumps([{
                    'filename': 'fixture-sop-state.html', 'artifact_revision': 3, 'artifact_key': key}])
                with patch.object(sop_artifacts, 'graph_svg') as graph, patch.dict(os.environ, SOP_TEST_WRITE_FAIL='1'):
                    self.assertEqual(wrapper.main([]), 0)
                    self.assertEqual(wrapper.main(['init']), 0)
                    graph.assert_not_called()
                self.assertEqual(wrapper.main(['--help']), 0)
                os.environ['MULTICA_TASK_ID'] = 'third'
                self.assertEqual(wrapper.main([]), 0)
                self.assertEqual(wrapper.main(['recommend', '--thread', 'root']), 0)
                os.environ['MULTICA_SOP_CALLER_TYPE'] = 'member'
                os.environ.pop('MULTICA_AGENT_ID')
                os.environ.pop('MULTICA_TASK_ID')
                self.assertEqual(wrapper.main(['approve']), 0)
        self.assertEqual(len(diagrams), 6)
        self.assertFalse(list(self.root.rglob('*.html')))
        for (args, html), status, step in zip(diagrams,
                ['ready', 'review', 'review', 'review', 'decision', 'FINISHED'],
                ['submit', 'recommend', 'recommend', 'recommend', 'approve', '<strong>Next step</strong> None']):
            self.assertEqual(args[:2], ('attachment', 'upload'))
            self.assertEqual(Path(args[2]).name, 'fixture-sop-state.html')
            self.assertFalse(Path(args[2]).exists())
            self.assertEqual(args[3:-1], ('--issue', 'fixture-issue', '--replace', '--artifact-key'))
            self.assertTrue(args[-1])
            visible = html.split('<svg', 1)[0]
            self.assertIn('<strong>State</strong> ' + status, visible)
            self.assertIn('<strong>Delivery</strong> ' + ('member' if status == 'decision' else 'None'), visible)
            self.assertNotIn('<strong>Owner</strong>', visible)
            self.assertIn('Delivery: member', html)
            if status == 'decision':
                self.assertIn('Owner: member or A &amp; B', html)
                self.assertIn('draft-id', html)
            else:
                self.assertIn('Owner: member or reviewer (dynamic)', html)
            self.assertIn(step, visible)
            if status == 'review':
                self.assertIn('Review draft', visible)
                self.assertIn('Owner: A &amp; B', html)
        self.assertFalse(self.state())

    def test_dependencies_install_when_missing_and_report_install_failure(self):
        import wrapper

        binaries = self.root / 'installers'
        binaries.mkdir()
        shutil.copy2(self.root / 'bin/multica', binaries / 'multica')
        installer = binaries / 'apt-get'
        installer.write_text(f'''#!{sys.executable}
from pathlib import Path
import sys
root = Path(__file__).parent
with (root / 'installs').open('a') as log: log.write(sys.argv[-1] + '\\n')
print('package manager output')
if (root / 'fail').exists():
    print('installation refused', file=sys.stderr)
    sys.exit(9)
package = sys.argv[sys.argv.index('--id') + 1] if '--id' in sys.argv else sys.argv[-1]
name = {{'graphviz': 'dot', 'Graphviz.Graphviz': 'dot', 'bubblewrap': 'bwrap'}}[package]
tool = root / name
tool.write_text('#!/bin/sh\\nexit 0\\n')
tool.chmod(0o755)
''')
        installer.chmod(0o755)
        sudo = binaries / 'sudo'
        sudo.write_text('#!/bin/sh\nshift\nexec "$@"\n')
        sudo.chmod(0o755)
        with patch.dict(os.environ, PATH=str(binaries)):
            for name, package in (('dot', 'graphviz'), ('bwrap', 'bubblewrap')):
                self.assertEqual(wrapper.ensure_command(name, package), str(binaries / name))
                self.assertEqual(wrapper.ensure_command(name, package), str(binaries / name))
        self.assertEqual((binaries / 'installs').read_text().splitlines(), ['graphviz', 'bubblewrap'])
        (binaries / 'dot').unlink()
        (binaries / 'fail').touch()
        self.env['PATH'] = str(binaries)
        (self.package / 'controller.py').write_text('''from sop import Option, State, Workflow
from wrapper import ensure_command
def install(args, context): ensure_command('dot', 'graphviz')
workflow = Workflow(
    Option('install', 'Install', install),
    State('start', 'Start', initial=True),
    State('finished', 'Done', final=True),
    edges=(('start', 'install'), ('install', 'finished')),
)
''')
        self.run_sop('--help', json_output=False)
        self.assertEqual((binaries / 'installs').read_text().splitlines(), ['graphviz', 'bubblewrap'])
        self.assertEqual(self.run_sop()['status'], 'start')
        self.assertEqual((binaries / 'installs').read_text().splitlines(), ['graphviz', 'bubblewrap', 'graphviz'])
        failed = self.run_sop('install', valid=False)
        self.assertEqual(failed['error']['code'], 'dependency_install_failed')
        self.assertIn('installation refused', failed['error']['message'])
        self.assertIn('Resolve the installation error for graphviz', failed['instruction'])
        self.assertEqual((binaries / 'installs').read_text().splitlines(), ['graphviz', 'bubblewrap', 'graphviz', 'graphviz'])
        self.assertEqual(failed['status'], 'start')
        (binaries / 'fail').unlink()
        installer.rename(binaries / 'winget')
        with patch.dict(os.environ, PATH=str(binaries)):
            self.assertEqual(wrapper.ensure_command('dot', 'graphviz'), str(binaries / 'dot'))
        self.assertEqual((binaries / 'installs').read_text().splitlines()[-1], 'Graphviz.Graphviz')

    def test_config_payload_is_uploaded_and_returned_id_is_shared(self):
        import common
        reference = {'issue_id': 'installer', 'filename': 'master.json'}
        uploads, posts = [], []

        def upload(*args):
            if args[:2] == ('attachment', 'upload'):
                path = Path(args[2])
                self.assertEqual(args[3:], ('--issue', 'installer'))
                uploads.append((path.name, path.read_text()))
                return {'id': 'first' if len(uploads) == 1 else 'replacement'}

        def request(path, body, content_type):
            self.assertEqual(path, '/api/issues/installer/comments')
            posts.append(json.loads(body))
            return {'id': 'comment'}

        with patch.object(common, 'request', side_effect=request), patch.object(common, 'cli', side_effect=upload) as cli:
            self.assertEqual(common.write_config(reference, {'setting': 1}, 'thread'), {'id': 'comment'})
            self.assertEqual(reference['attachment_id'], 'first')
            common.write_config(reference, {'setting': 2}, 'thread')
            self.assertEqual(reference['attachment_id'], 'replacement')
            self.assertEqual(json.loads(uploads[-1][1]), {'setting': 2})
            self.assertEqual(posts[-1]['parent_id'], 'thread')
            common.link_config('MAIN', reference)
            common.link_config('developer', reference, common.DELEGATION_KEY)
            common.link_config('reviewer', reference, common.DELEGATION_KEY)
            for call in cli.call_args_list[-3:]:
                value = json.loads(call.args[call.args.index('--value') + 1])
                self.assertEqual(value['attachment_id'], 'replacement')
                self.assertNotIn('setting', value)
            failed = {'issue_id': 'installer', 'filename': 'master.json'}
            with patch.object(common, 'comment', side_effect=ValueError('Announcement unavailable')):
                with self.assertRaisesRegex(ValueError, 'Resource uploaded as replacement'):
                    common.write_config(failed, {'setting': 3})
            self.assertEqual(failed['attachment_id'], 'replacement')
            regular = {'issue_id': 'installer', 'filename': 'report.html'}
            common.write_artifact(regular, '<p>Result</p>', 'thread')
            self.assertEqual(posts[-1], {'content': '/note report.html', 'parent_id': 'thread', 'attachment_ids': ['replacement']})
            self.assertNotIn('attachment_id', regular)
            self.assertEqual(uploads[-1], ('report.html', '<p>Result</p>'))
        self.assertEqual(posts[0]['attachment_ids'], ['first'])
        self.assertEqual(posts[1]['attachment_ids'], ['replacement'])
        self.assertEqual([name for name, _ in uploads[:-1]], ['master.json'] * 3)

    def test_configured_preview_uses_pair_declarations_and_resolved_output(self):
        (self.package / 'controller.py').write_text('''from sop import Branch, FINISHED, Option, Parameter, State, Workflow
def publish(args, context):
    context['state']['note'] = args.note
    return {'this_round_reply_guidance': 'Published ' + args.note + '.'}
def review(context):
    return {'instruction': 'Review ' + context['state'].get('note', 'draft') + '.'}
workflow = Workflow(
    State('start', 'Choose <literal>.', initial=True),
    Option('publish', 'Publish.', publish, params=(Parameter('--note', 'Note'),),
           this_round_reply_guidance_preview='Published {note}.'),
    Branch('route', 'Select review.', select=lambda args, context: 'review'),
    State('review', 'Review the publication.', view=review, preview='Review {note}.'),
    State('complete', 'Complete the review.', final=True),
    edges=(('start', 'publish'), ('start', 'review'), ('start', 'route'), ('start', FINISHED),
           ('publish', 'route'), ('route', 'review'), ('review', 'complete')))
''')
        initial = self.run_sop()
        current = self.run_sop('publish', '--note', 'report')
        self.assertEqual(current, {'status': 'review', 'instruction': 'Published report.'})
        resumed = self.run_sop('--help')
        self.assertIn('Review report.', resumed['instruction'])
        self.assertEqual(resumed['next_step'][0]['command'], 'multica sop run fixture-sop complete')
        import sop_artifacts
        import wrapper

        wrapper.ROOT, wrapper.STATE_DIR, wrapper.SOP_NAME = self.package, self.state_dir, self.skill_name()
        (self.package / 'config.json').write_text('{"setting": true}')
        controller = wrapper.load_controller()
        def forbidden(*args):
            """```dot
            digraph publish { draft -> driver -> route;
                route -> review [label="pass, reset count"];
                route -> absent [label="unused"]; }
            ```"""
            self.fail('Static compilation evaluated a runtime hook')
        workflow = controller.workflow
        workflow.options['publish'].owner = workflow.options['publish'].action = workflow.branches['route'].select = forbidden
        for state in workflow.states.values():
            state.precheck = state.delivery = state.options = forbidden
            if state.view:
                state.view = forbidden
        preview = sop_artifacts.compile_preview(controller)
        self.assertEqual(set(preview['nodes']), {'start', 'publish', 'route', 'review', 'complete', 'FINISHED'})
        self.assertEqual(preview['edges'], [list(pair) for pair in workflow.graph()[1]])
        self.assertEqual(preview['nodes']['start']['instruction'], 'Choose <literal>.')
        self.assertEqual(preview['nodes']['review']['instruction'], 'Review {note}.')
        self.assertEqual([{k: v for k, v in choice.items() if k != 'node'}
                          for choice in preview['nodes']['start']['next_step']], initial['next_step'][:-1])
        self.assertEqual(preview['nodes']['complete']['next_step'], [])
        self.assertNotIn('next_step', preview['nodes']['FINISHED'])
        self.assertEqual(preview['nodes']['publish']['destinations'], ['route'])
        self.assertEqual(preview['nodes']['route']['destinations'], ['review'])
        self.assertEqual(preview['nodes']['publish']['parameters'][0]['flag'], '--note')
        self.assertEqual(preview['nodes']['publish']['this_round_reply_guidance'], 'Published {note}.')
        self.assertTrue(all('target' not in node and 'routes' not in node for node in preview['nodes'].values()))
        workflow.states['review'].preview = None
        with self.assertRaisesRegex(ValueError, 'State review.*explicit static preview'):
            sop_artifacts.compile_preview(controller)
        workflow.states['review'].preview = 'Review {note}.'
        self.assertEqual(preview['nodes']['review']['delivery'], 'forbidden (dynamic)')
        self.assertEqual(preview['nodes']['publish']['owner'], 'forbidden (dynamic)')
        context = {'issue_id': 'fixture-issue', 'argv': ['publish', '--note', 'report'],
                   'output': {**resumed, 'workspace': 'private-workspace', 'data': {'private': True}},
                   'action_outputs': {'publish': {'this_round_reply_guidance': 'Published report.'}}}
        with patch.object(sop_artifacts, 'upload_issue_file') as upload:
            sop_artifacts.publish_artifacts(context, controller, {'status': 'review', 'state_changed': True})
        upload.assert_called_once()
        reference, html = upload.call_args.args[:2]
        self.assertEqual(reference['filename'], 'fixture-sop-state.html')
        data = json.loads(html.split('<script id="sop-data" type="application/json">', 1)[1].split('</script>', 1)[0])
        self.assertEqual(data['template'], preview)
        self.assertEqual(data['current'], resumed)
        self.assertEqual(data['actions']['publish'], {'this_round_reply_guidance': 'Published report.'})
        self.assertTrue(all('data' not in node for node in preview['nodes'].values()))
        self.assertNotIn('private-workspace', html)
        self.assertNotIn('<svg', json.dumps(data))
        self.assertTrue(all('this_round_reply_guidance' not in choice
                            for node in preview['nodes'].values() for choice in node.get('next_step', [])))
        for name in preview['nodes']:
            self.assertEqual(html.count('id="state_' + name + '"'), 1)
        overview = html.split('<div class="diagram" id="workflow">', 1)[1].split('</div>', 1)[0]
        labels = {edge.findtext('{*}title'): edge.findtext('{*}text')
                  for edge in ET.fromstring(overview).iterfind(".//{*}g[@class='edge']")
                  if edge.find('{*}text') is not None}
        self.assertEqual(labels, {'route->review': 'pass, reset count'})
        self.assertNotIn('unused', overview)
        self.assertNotIn('data.edges', html)
        self.assertNotIn('chart_', html)
        self.assertNotIn('<script src=', html)
        self.assertEqual(self.run_sop('complete')['status'], 'complete')
        with patch.object(sop_artifacts.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(wrapper.SOPError, 'no supported package manager'):
                sop_artifacts.graph_svg('digraph { a -> b; }', 'missing_tool')
        with self.assertRaisesRegex(ValueError, 'Invalid DOT diagram'):
            sop_artifacts.graph_svg('digraph { broken -> }', 'invalid_dot')
