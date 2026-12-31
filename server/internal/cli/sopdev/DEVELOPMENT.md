# Create a symbolic SoP

`State.delivery` routes the question. `State.view` supplies the card text
and optional attachment. `Option.owner` decides who can take each action.

## Start with the review gallery

```sh
multica sop dev init .agents/skills/review --feature-rich
multica sop dev validate .agents/skills/review
```

The CLI supplies the Python 3 engine. Each skill gets `SKILL.md`,
`controller.py` and this guide (`multica sop docs`). Use `--minimal` for a
plain workflow with one state and one action.

Start or resume with `multica sop run review`. Outside a task, pass
`--issue <id>` on each call. Use `--help` to recall the current guidance.

In `controller.py`, export `workflow = Workflow(...)`. Mark one state
`initial=True` and connect nodes with `(source, destination)` pairs in
`edges`. A state pauses for a choice. Each action path must reach a state
or `FINISHED`.

## Share one decision

`submit` saves the agent ID from `--reviewer-id`. Only that agent can run
`recommend`, which opens the question and returns `this_round_reply_guidance`
asking the caller to wait.

```python
State('decision', 'Approve or request rework.', delivery='member',
      view=decision, preview='{summary}'),
Option('approve', 'Approve', owner='member'),
Option('rework', 'Request rework', owner=('member', reviewer)),
```

### Where the question appears

`delivery='member'` means “post in the source issue.” It grants no permissions.
The engine uses the triggering comment or `--thread <comment-id>` for the
source thread. To forward a link to the same question, set
`delivery={'issue_id': target_issue, 'thread': target_comment}` using the
destination UUIDs. Omit `delivery` to return choices directly to the caller.

### What the card shows

`decision(context)` returns the summary as `instruction` and an optional
`attachment_id`. The engine adds the available options. The diagram uses
the literal `preview` without calling the view.

### Who can act

`owner='member'` reserves approval for members. For one agent, use its ID
or a callback like `reviewer(context)` that returns the ID at run time.
The tuple on `rework` lets either a member or that agent request changes.
Omit `owner` to allow any caller.

For direct commands, the engine checks the caller. For remote answers, it
verifies who replied to the current source question and matches the command
arguments to that reply. The assigned agent's daemon runs the action on the
respondent's behalf. An unauthorized choice leaves the question open.
