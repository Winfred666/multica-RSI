# Run a procedure with member approval

The review gallery asks a member to approve a release or request changes.

Use an RSI server, web client, daemon and CLI built from the same revision. The daemon needs Python 3. Choose a test issue assigned to an online agent.

## Create the review skill

```sh
multica sop dev init .agents/skills/review --feature-rich
multica sop dev validate .agents/skills/review
```

Commit the skill in the repository the assigned agent uses, or import the skill folder and attach it to the agent. Only run controllers you trust.

## Ask for a decision

In an issue comment, ask the assigned agent to run these commands in its checkout. This example uses the agent's own ID for review. To include a report, add `--attachment-id <file-id>` to `submit`.

```sh
multica sop run review
multica sop run review submit --reviewer-id "$MULTICA_AGENT_ID" --summary "Check the proposed release."
multica sop run review recommend
```

Open the question under your comment. `State.delivery` routes it to this thread. `State.view` supplies the summary and any attached report. Each `Option.owner` controls who can choose that action.

- **Approve** ends the run at `FINISHED`. Only a member can approve.
- **Request rework** returns the run to `ready`. A member or the named reviewer can choose it.

The daemon executes the verified respondent's choice. If the reviewer tries to approve, the question stays open. Use `multica sop run review --help` inside the task to refresh it without repeating `recommend`.

See `multica sop docs` for forwarding to another issue and the [startup kit](../harness/README.md) for workspace installation.
