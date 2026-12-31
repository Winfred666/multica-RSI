from common import agent_name
from sop import FINISHED, Option, Parameter, State, Workflow


def submit(args, context):
    context['state'].update(
        summary=args.summary,
        reviewer_id=args.reviewer_id, attachment_id=args.attachment_id,
    )
    if args.reviewer_id == context['agent_id']:
        return {}
    return {'this_round_reply_guidance': (
        f"Reply in this issue to [@{agent_name(args.reviewer_id)}](mention://agent/{args.reviewer_id}): "
        f"Please review: {args.summary}. Run `multica sop run {context['skill']}` "
        "in this checkout for your choices. Then end this turn; do not choose for the reviewer."
    )}


def reviewer(context):
    return context['state']['reviewer_id']


def review(context):
    return {'instruction': f"Review: {context['state']['summary']}. Recommend it when satisfied."}


def recommend(args, context):
    return {'this_round_reply_guidance': 'End this turn and wait for the decision.'}


def decision(context):
    state = context['state']
    return {'instruction': state['summary'], 'attachment_id': state.get('attachment_id')}


workflow = Workflow(
    State('ready', 'Submit a request to a named reviewer.', initial=True),
    Option('submit', 'Request peer review', submit,
           params=(Parameter('--reviewer-id', 'Reviewer agent UUID'),
                   Parameter('--summary', 'What the reviewer should check'),
                   Parameter('--attachment-id', 'File to show on the decision card', required=False)),
           this_round_reply_guidance_preview=(
               'Reply in this issue to [@Reviewer](mention://agent/{reviewer_id}): '
               'Please review: {summary}. Run `multica sop run {skill}` in this checkout '
               'for your choices. Then end this turn; do not choose for the reviewer.')),
    State('review', 'Review the request.', view=review,
          preview='Review: {summary}. Recommend it when satisfied.'),
    Option('recommend', 'Request approval', recommend, owner=reviewer,
           this_round_reply_guidance_preview='End this turn and wait for the decision.'),
    State('decision', 'Approve or request rework.', delivery='member',
          view=decision, preview='{summary}'),
    Option('approve', 'Approve', owner='member'),
    Option('rework', 'Request rework', owner=('member', reviewer)),
    edges=(('ready', 'submit'), ('submit', 'review'),
           ('review', 'recommend'), ('recommend', 'decision'),
           ('decision', 'approve'), ('approve', FINISHED),
           ('decision', 'rework'), ('rework', 'ready')),
)
