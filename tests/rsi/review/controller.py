"""Review decisions with an observable action for each accepted answer."""
import json
from pathlib import Path
from sop import FINISHED, Option, Parameter, State, Workflow


def owner(context):
    return json.loads(Path('fixture.json').read_text()).get('destination') or {
        'issue_id': context['issue_id'], 'thread': context['native_comment_id'] or '',
        'id': '', 'content': 'Review the proposal.'}


def record(args, context):
    """```dot
    digraph record { approve -> confirm [label="review accepted"]; }
    ```"""
    with Path('actions').open('a') as file:
        print(args.event, file=file)


workflow = Workflow(
    State('ready', 'Submit the proposal.', initial=True),
    Option('submit', 'Request review'),
    State('decision', 'Choose a response.', owner=owner),
    Option('candidate_ready', 'Candidate ready', record),
    Option('approve', 'Approve', record, params=(Parameter('--reason', 'Reason'),)),
    Option('decline', 'Decline', record),
    State('confirm', 'Confirm the release.', owner=owner),
    Option('publish', 'Publish', record),
    edges=(('ready', 'submit'), ('submit', 'decision'), ('decision', 'approve'),
           ('approve', 'confirm'), ('decision', 'decline'), ('decline', FINISHED),
           ('decision', 'candidate_ready'), ('candidate_ready', FINISHED),
           ('confirm', 'publish'), ('publish', FINISHED)),
)
