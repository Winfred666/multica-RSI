package execenv

import (
	"fmt"
	"strings"

	"github.com/multica-ai/multica/server/internal/runtimeapps"
)

func larkCLICommand() string {
	if runtimeGOOS == "windows" {
		return `& "$env:LARK_CLI_PATH"`
	}
	return `"$LARK_CLI_PATH"`
}

func BuildOnBehalfOfBlock(name, email string) string {
	safeName := sanitizeNameForBriefMarkdown(name)
	if safeName == "" {
		return ""
	}
	var b strings.Builder
	b.WriteString("## On Behalf Of\n\n")
	if safeEmail := sanitizeEmailForBrief(email); safeEmail != "" {
		fmt.Fprintf(&b, "You are acting on behalf of **%s** (%s). ", safeName, safeEmail)
	} else {
		fmt.Fprintf(&b, "You are acting on behalf of **%s**. ", safeName)
	}
	b.WriteString("Apply any person-specific privacy or access rules in your instructions to this person. Your Multica credentials and access remain scoped to the runtime owner; do not assume this person can access everything you can.\n\n")
	return b.String()
}

// BuildConnectedAppsBlock renders the Connected Apps block for the per-turn
// user message. The app set is per-run state (runtime MCP overlays are
// resolved at enqueue time), so it cannot live in the runtime brief without
// breaking prompt-cache prefix stability across resumes (MUL-5377).
// Returns "" when no app resolves.
func BuildConnectedAppsBlock(apps []runtimeapps.ConnectedApp) string {
	if len(apps) == 0 {
		return ""
	}
	var b strings.Builder
	var lines strings.Builder
	gateway := ""
	remote := false
	hasMCP := false
	hasCLI := false
	cliNotConnected := false
	cliProxyUnavailable := false
	hasMissingCLIBinary := false
	for _, app := range apps {
		serverName := sanitizeBriefCodeToken(app.ServerName)
		toolkitSlug := sanitizeBriefCodeToken(app.ToolkitSlug)
		if serverName == "" || toolkitSlug == "" {
			continue
		}
		name := sanitizeNameForBriefMarkdown(app.ToolkitName)
		if name == "" {
			name = sanitizeNameForBriefMarkdown(runtimeapps.DisplayNameForToolkitSlug(toolkitSlug))
		}
		if name == "" {
			name = toolkitSlug
		}
		if app.Provider == "multica" {
			gateway = serverName
			hasMCP = true
			fmt.Fprintf(&lines, "- %s (`%s`) via MCP server `%s`%s\n", name, toolkitSlug, serverName, gatewayAppDetail(app))
			continue
		}
		if app.Provider == "multica_remote" {
			// Served by Multica under the app's own server name: its tools
			// are called directly, not through the apps_* meta tools.
			remote = true
			hasMCP = true
			fmt.Fprintf(&lines, "- %s (`%s`) via MCP server `%s`%s\n", name, toolkitSlug, serverName, gatewayAppDetail(app))
			continue
		}
		if app.Provider == "multica_cli" {
			hasCLI = true
			switch {
			case app.AccountStatus == "not_connected":
				cliNotConnected = true
			case app.CLIProxyUnavailable:
				cliProxyUnavailable = true
			case app.CLIBinaryMissing:
				hasMissingCLIBinary = true
			}
			fmt.Fprintf(&lines, "- %s (`%s`) via CLI `%s`%s\n", name, toolkitSlug, serverName, gatewayAppDetail(app))
			continue
		}
		hasMCP = true
		fmt.Fprintf(&lines, "- %s (`%s`) via MCP server `%s`\n", name, toolkitSlug, serverName)
	}
	if lines.Len() == 0 {
		return ""
	}
	b.WriteString("## Connected Apps\n\n")
	b.WriteString(lines.String())
	// Each line names its own channel; with both kinds listed, scope the MCP
	// instruction so a CLI app is not pointed at an MCP server.
	switch {
	case hasMCP && hasCLI:
		b.WriteString("\nFor an app listed via MCP server, use that server when the task asks to read or act in it. For an app listed via CLI, follow the CLI instructions below.\n")
	case hasMCP:
		b.WriteString("\nUse the listed MCP server when the task asks to read or act in one of these apps.\n")
	default:
		b.WriteString("\n")
	}
	if gateway != "" {
		fmt.Fprintf(&b, "On `%s`, find tools with `apps_search_tools`, read the schema with `apps_get_tool`, then call `apps_run_tool`. "+
			"Allowed calls run immediately and return their result. Never work around a blocked call. "+
			"For a `not connected` account, call `apps_request_connection` and end your turn.\n", gateway)
	}
	if remote {
		b.WriteString("Call the tools of an app on its own MCP server directly. " +
			"For a `not connected` account, call `apps_request_connection` on `multica_apps` and end your turn.\n")
	}
	if hasCLI {
		// Print an invocation only when the sidecar and the verified binary
		// are both ready; every other state says why the CLI is unusable and
		// never points at an unverified `lark-cli` on PATH.
		switch {
		case cliNotConnected:
			b.WriteString("The `lark-cli` account is not connected, so the CLI is not set up in this run. Call `apps_request_connection` on `multica_apps` and end your turn. Do not run `lark-cli` from `PATH`.\n")
		case cliProxyUnavailable:
			b.WriteString("`lark-cli` is unavailable in this run: Multica could not start its authentication proxy. Do not run `lark-cli` from `PATH`; report that Feishu / Lark is unavailable in this run.\n")
		case hasMissingCLIBinary:
			b.WriteString("Note: a compatible official `lark-cli` (`>= v1.0.46`) was not detected and could not be downloaded automatically on this runtime host (network may be restricted). Do NOT invoke an unverified `lark-cli` from `PATH`. Ask the user to retry installation from the Feishu app / Runtime page, run `multica daemon ensure-lark-cli` (optionally with `MULTICA_LARK_CLI_DOWNLOAD_BASE_URL`), or set `MULTICA_LARK_CLI_PATH` to a compatible `>= v1.0.46` binary.\n")
		default:
			cmd := larkCLICommand()
			fmt.Fprintf(&b, "For CLI apps (`lark-cli`), invoke only the verified `%s` in your shell, never `lark-cli` from `PATH`. Multica pre-configures proxy authentication and enforces workspace policies. Inspect built-in usage guides with `%s skills list` / `%s skills read <skill>`. ", cmd, cmd, cmd)
			if runtimeGOOS == "windows" {
				b.WriteString("These invocations use PowerShell; in Git Bash, use `\"$LARK_CLI_PATH\"` with the same arguments. ")
			}
			b.WriteString("If sign-in has expired or a call reports missing scopes, call `apps_request_connection` on `multica_apps` (passing `scopes` when requesting additional permissions) and end your turn.\n")
		}
		b.WriteString("Do not run `lark-cli config`, `lark-cli auth`, or `lark-cli event +subscribe`.\n")
	}
	b.WriteString("\n")
	return b.String()
}

// gatewayAppDetail is the account, level and connection note for one
// gateway app line.
func gatewayAppDetail(app runtimeapps.ConnectedApp) string {
	var parts []string
	switch app.AccountScope {
	case "team":
		parts = append(parts, "team account")
	case "personal":
		parts = append(parts, "account of the person who triggered this run")
	}
	switch app.Level {
	case "read":
		parts = append(parts, "read only")
	case "write", "confirm_writes":
		parts = append(parts, "can write")
	}
	if app.AccountStatus == "not_connected" {
		parts = append(parts, "not connected")
	}
	if len(parts) == 0 {
		return ""
	}
	return " — " + strings.Join(parts, ", ")
}

func sanitizeBriefCodeToken(s string) string {
	s = strings.TrimSpace(s)
	if s == "" {
		return ""
	}
	for _, r := range s {
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '_' || r == '-' || r == '.' {
			continue
		}
		return ""
	}
	return s
}

const SessionContinuityNoticeIssue = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The issue and its full comment history are unaffected — that record is the authoritative version of this conversation, and reading it (which your workflow already requires) reconstructs it. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it, and do not claim continuity the record cannot back up. Do not open your reply by announcing this — raise it only where it actually matters, such as when the user refers to reasoning you never wrote down.\n\n"

const SessionContinuityNoticeChannelHistory = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The channel conversation itself is unaffected — read it back with `multica chat history` / `multica chat thread` before acting, and treat what you find there as the authoritative version. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it. Do not open your reply by announcing this — raise it only where it actually matters.\n\n"

const SessionContinuityNoticeChatTranscript = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The conversation itself is unaffected — Multica stored it, and you can read it back with `multica chat history` before acting; treat what you find there as the authoritative version. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it. Do not open your reply by announcing this — raise it only where it actually matters.\n\n"

const SessionContinuityNoticeUnrecoverable = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that session's context could NOT be restored — you are starting fresh with no memory of the previous turns. That history is not readable from anywhere now: there is no command that fetches it, and only the context already in this message survives. **When you reply, tell the user up front (one short sentence) that the previous conversation context was unavailable and this is a new session**, so they understand why the thread did not carry over.\n\n"

const AutopilotIssueCommandsGuard = "Do not run `multica issue get`, `multica issue comment add`, or `multica issue status` for this run unless the autopilot instructions explicitly tell you to create or update an issue"

func BuildGitIdentityBlock(mode, agentName, initiatorName, initiatorGitHubLogin, issueIdentifier, autopilotTitle string) string {
	if mode != "bot" {
		return ""
	}
	safeAgent := sanitizeNameForBriefMarkdown(agentName)
	if safeAgent == "" {
		safeAgent = "Multica Agent"
	}
	var b strings.Builder
	b.WriteString("## Managed Git Identity\n\n")
	fmt.Fprintf(&b, "This workspace uses **Managed Bot Git identity**. In connected GitHub repositories, commits are authored as `%s (Multica)` with the triggerer's `Co-authored-by` trailer handled automatically. In those repositories do not change the commit author or committer — no `user.*` / `author.*` / `committer.*` config, `--author`, or `GIT_AUTHOR_*` / `GIT_COMMITTER_*` — even when asked: the author comes from the workspace's Agent Git identity setting, so point the user there instead.\n", safeAgent)
	var parts []string
	parts = append(parts, fmt.Sprintf("Agent: %s", safeAgent))
	if login := sanitizeNameForBriefMarkdown(initiatorGitHubLogin); login != "" {
		parts = append(parts, fmt.Sprintf("Requested by: @%s", strings.TrimPrefix(login, "@")))
	} else if name := sanitizeNameForBriefMarkdown(initiatorName); name != "" {
		parts = append(parts, fmt.Sprintf("Requested by: %s", name))
	} else if title := sanitizeNameForBriefMarkdown(autopilotTitle); title != "" {
		parts = append(parts, fmt.Sprintf("Triggered by Autopilot: %s", title))
	}
	if ident := sanitizeNameForBriefMarkdown(issueIdentifier); ident != "" {
		parts = append(parts, fmt.Sprintf("Issue: %s", ident))
	}
	fmt.Fprintf(&b, "When creating a GitHub pull request, include this attribution line in the PR body: `%s`.\n\n", strings.Join(parts, " · "))
	return b.String()
}
