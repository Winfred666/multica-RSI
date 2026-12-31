"""Review decisions with an observable action for each accepted answer."""
import json
from pathlib import Path
from sop import FINISHED, Option, Parameter, State, Workflow


def fixture():
    return json.loads(Path('fixture.json').read_text())


def delivery(context):
    target = fixture().get('destination')
    if not target:
        return 'member'
    return {key: target[key] for key in ('issue_id', 'thread')}


def reviewer(context):
    return fixture()['reviewer']


def decision(context):
    message = fixture().get('destination', {}).get('content', 'Review the proposal.')
    return {'instruction': message.removeprefix('/note').strip()}


def submit(args, context):
    return {'this_round_reply_guidance': 'Wait for the review.'}


def record(args, context):
    """```dot
    digraph record { approve -> confirm [label="review accepted"]; }
    ```"""
    with Path('actions').open('a') as file:
        print(args.event, file=file)


workflow = Workflow(
    State('ready', 'Submit the proposal.', initial=True),
    Option('submit', 'Request review', submit),
    State('decision', 'Choose a response.', delivery=delivery, view=decision, preview='Review the proposal.'),
    Option('candidate_ready', 'Candidate ready', record, owner=reviewer),
    Option('approve', 'Approve', record, owner='member', params=(Parameter('--reason', 'Reason'),)),
    Option('decline', 'Decline', record, owner=('member', reviewer)),
    State('confirm', 'Confirm the release.', delivery=delivery),
    Option('publish', 'Publish', record, owner='member'),
    edges=(('ready', 'submit'), ('submit', 'decision'), ('decision', 'approve'),
           ('approve', 'confirm'), ('decision', 'decline'), ('decline', FINISHED),
           ('decision', 'candidate_ready'), ('candidate_ready', FINISHED),
           ('confirm', 'publish'), ('publish', FINISHED)),
)
