---
name: harness-backup-restore
description: Install the startup kit or transfer a workspace's prompt, skills, agents, MCP bindings and plugins.
---

Run `python3 <this-skill-directory>/scripts/harness.py --help` with the target
workspace's `MULTICA_SERVER_URL`, `MULTICA_WORKSPACE_ID` and `MULTICA_TOKEN`.
This optional client uses the same workspace package API as Settings and the CLI.

```sh
python3 <this-skill-directory>/scripts/harness.py backup --output harness-backup.json
python3 <this-skill-directory>/scripts/harness.py restore --input harness-backup.json
python3 <this-skill-directory>/scripts/harness.py install
```

Use a member token for a workspace owner or admin. Keep exports private.
They contain instructions and executable skills. Export excludes runtime
credentials, custom agent arguments and private MCP configuration. Set up
matching MCP servers by name in the destination before restoring bindings.

Install fetches the default kit, updates its named skills and sets the startup
prompt. `--keep-context` preserves the current prompt. Use `--without-plugins`
when backing up to exclude plugin bundles.

Backup reads inventory summaries, then downloads the selected content once.
Restore updates matching skill names and plugin keys. System skill classification
cannot change on import. Changed plugin code needs a new version. Imported
agents get new IDs, start offline and private, and belong to the importer.
Bind a runtime before use. Backups exclude projects and issues. All selected
changes commit together or roll back together.
