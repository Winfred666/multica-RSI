# Run a procedure with a human decision

A symbolic SoP is a skill with a Python controller. Its states describe where to pause and its options describe the allowed next steps. The issue stores the current state. The assigned agent's daemon runs submitted choices without starting a model.

Use an RSI server, web client, daemon and CLI built from the same revision. The previous RSI CLI cannot load task credentials from a pooled session. The daemon needs Python 3. Choose a test issue assigned to an online agent with access to the skill.

## Try a normal run

From a checkout with the RSI CLI on your path, set `ISSUE_ID` to your test issue. The CLI takes the workspace from your profile.

```sh
multica sop dev init .agents/skills/first-run --minimal
multica sop dev validate .agents/skills/first-run
multica sop run first-run --issue "$ISSUE_ID"
multica sop run first-run finish --issue "$ISSUE_ID"
```

The first call returns `ready`. The last returns `FINISHED` and clears the procedure's metadata. Other metadata stays in place.

## Ask for a decision

Create a second skill with `multica sop dev init .agents/skills/review --minimal`. Replace its `controller.py` with the following example.

```python
from sop import FINISHED, Option, Parameter, State, Workflow


def request_review(args, context):
    context["state"]["subject"] = args.subject
    return {"this_round_reply_guidance": "Wait for a human decision. Do not select an option."}


def reviewer(context):
    return {"issue_id": context["issue_id"], "thread": context.get("native_comment_id") or "",
            "id": "", "content": "Check the proposal before deciding."}


def proposal(context):
    return {"instruction": "Review " + context["state"]["subject"] + "."}


workflow = Workflow(
    State("ready", "Prepare a proposal.", initial=True),
    Option("submit", "Request a decision", request_review,
           params=(Parameter("--subject", "Subject"),),
           this_round_reply_guidance_preview="Wait for an answer."),
    State("decision", "Human decision", owner=reviewer, view=proposal, preview="Review {subject}."),
    Option("approve", "Approve", params=(Parameter("--reason", "Reason"),)),
    Option("decline", "Decline"),
    edges=(("ready", "submit"), ("submit", "decision"),
           ("decision", "approve"), ("approve", FINISHED),
           ("decision", "decline"), ("decline", FINISHED)),
)
```

Validate it with `multica sop dev validate .agents/skills/review`. Commit the skill in the repository the agent uses, or import the skill folder and attach it to the agent. Only run controllers you trust.

Ask the assigned agent in an issue comment to run these commands in its checkout. The comment provides the thread. Keep the initial run and its reply on the same daemon so the saved working directory is available.

```sh
multica sop run review
multica sop run review submit --subject "the proposed release"
```

Open the issue thread. Select **Approve**, enter a reason and submit, or select **Decline**. The form locks when the decision is accepted. Reload to see the recorded answer. A queued command is still pending until the controller has updated the question.

For review in another issue, have `reviewer` return the destination issue UUID and thread comment UUID. The destination shows the source question. The answer runs on the source issue and updates both threads. To recall the current state without repeating an action, use `multica sop run review --help` inside the task.

If the next state asks for a second decision, the first answer stays locked and a new question appears in the same thread. If a run saved that new state but failed to post the question, check the saved state with `--help` first. For a procedure named `review`, reply in the original thread with `!sop-remote review {"args":[]}`. This asks the assigned daemon to publish the pending question without repeating the previous action.

See `multica sop docs` for the workflow API and the [startup kit](../harness/README.md) for workspace installation.
