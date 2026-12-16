# Workspace packages

Workspace owners and admins can use **Settings → Workspace → Workspace packages** or the CLI. Use a signed-in member session or member PAT. Agent runs and machine credentials cannot transfer packages.

## Install the startup kit

```sh
multica workspace package --default --output json > startup.json
multica workspace import --file startup.json --inspect --output json
multica workspace import --file startup.json --output json
```

Inspect the selection first. Importing the full kit updates the prompt and matching skills. Supply `--selection-file` to choose a subset. System skills attach to newly created agents. Existing agents keep their current bindings.

## API

The routes below are relative to `/api/workspaces/{id}`.

| Method | Path | Request | Response |
| --- | --- | --- | --- |
| GET | `/package` | Optional inventory page | Counts and summaries |
| GET | `/package/default` | | Embedded startup package |
| POST | `/export` | Selection | Selected JSON package |
| POST | `/import/inspect` | `{package, selection?}` | Validated counts and summaries |
| POST | `/import` | `{package, selection?}` | Imported counts |

A selection contains ID arrays for `projects`, `issues`, `agents`, `skills`, `mcps` and `plugins`, plus a `system_prompt` boolean. Export selects nothing by default. Omitting the import selection imports all resources. An empty object selects nothing.

Request a summary page using `?category=skills&limit=50&offset=0`. The maximum page size is 100. Responses include `counts` and optional `items` with ID, name, system-skill flag or plugin key. The inventory and export honor private project membership. Choosing a project does not select its issues. References to unselected resources are removed.

## Portability

The [Go package types](../../server/internal/handler/workspace_package.go) define schema version 1. The request limit is 64 MiB. Import validates the selection and commits all changes in one transaction.

- Protect package files. They can contain private instructions, issue descriptions and executable skills.
- Skills include their supporting files. Matching names retain their identity and bindings. A change of system-skill classification is a conflict.
- Imported agents start offline and private, owned by the importer. Bind a runtime and configure any custom arguments or credentials in the destination. Export omits agent environment variables, custom arguments and private MCP configuration.
- Shared MCP servers travel by name. Configure matching names in the destination before restoring their bindings. An explicitly supplied MCP configuration updates the destination through the server's credential codec.
- Machine-local project directories and workspace-specific issue property definitions cannot move between workspaces. Imported work receives new IDs. A package does not copy task history, comments, files or active daemon working directories.
- Optional plugin bundles use the server's plugin service and require its feature flag. Published versions are immutable. The startup kit includes no hosted hooks or execution credentials.

Use `multica workspace export --selection-file selection.json --file work.json` to save selected resources, or `multica workspace create --name Example --slug example --import-file work.json` to import after creation. If import fails, the new workspace remains available for a corrected import.
