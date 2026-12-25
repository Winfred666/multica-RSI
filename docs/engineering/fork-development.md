# Multica-RSI development

Build the server and CLI from the same checkout. The local Go module in [harness](../../harness/README.md) supplies the default prompt and the workspace startup package. The CLI embeds the Python engine, templates and authoring guide. Keep the Go module paths under `github.com/multica-ai/multica`.

```sh
(cd server && go build ./cmd/server ./cmd/multica)
(cd harness && go test ./...)
python3 -B server/internal/cli/sop_test.py
PYTHONPATH=server/internal/cli/sop python3 -B -m unittest discover -s harness/tests
```

Before integrating upstream or publishing a release, run the [live regression SoP](../../.agents/skills/multica-rsi-release-check/SKILL.md) to `FINISHED`. It exercises the installed featssship workflow, cold and warm skill delivery, stale retries, persisted decisions, diagrams, thread ordering and Codex plugin inheritance.

## Delivery and prompts

An issue run receives the assignment and trigger in the turn prompt. The daemon renders the workspace template into the provider's runtime instructions. Plain workspace context supplements the default template. A custom template must retain the required agent, requester, project, status and runtime fields.

A successful natural reply becomes a comment under the triggering thread. A reply already posted by the same run suppresses duplicate delivery. Agent mentions use the normal invocation checks. Use an explicit comment when you need attachments or a different destination.

## Decision lifecycle

1. The CLI stores `sop.<name>` in the source issue's metadata and publishes a question in the invoking thread. Cross-issue requests link to that question.
2. The web client turns the selected option and filled parameters into a JSON argument array with the question ID. The server checks permission to invoke the assignee and queues a distinct `remote_sop` task.
3. The daemon loads the claimed skills and the source issue's saved state. It invokes the same CLI with the task's scoped token in the recorded working directory. A stale question ID fails before the controller runs.
4. The controller records the accepted answer on the question. Live comment updates refresh open views. The daemon consumes the command only after completion. A failed command leaves its diagnostic available.

Use the [working example](../SOP_SHOWCASE.md) to exercise normal and gated runs. Configuration files and optional DEBUG diagrams use issue attachments. Controller reports use comment attachments.

## Installation and upgrades

Use the [upstream merge skill](../../.agents/skills/multica-merge-latest-upstream/SKILL.md) to select a stable release and check whether upstream can resume existing SoPs.

The shell and PowerShell installers, CLI updater and daemon update UI use [RSI releases](https://github.com/Winfred666/multica-RSI/releases). A push to the main branch does not publish binaries. Build from source to test unreleased changes.

The database migrations accept an existing system-skill column and leave saved agent limits intact. Review the [workspace package format](workspace-packages.md) before moving prompts or controllers between workspaces.
