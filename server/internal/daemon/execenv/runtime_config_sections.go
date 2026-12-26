package execenv

import (
	"fmt"
	"slices"
	"sort"
	"strings"

	"github.com/multica-ai/multica/server/internal/runtimeapps"
)

// BuildOnBehalfOfBlock renders the run's authorization human in per-turn
// context. This value can change between runs on a resumed issue, so keeping
// it out of the runtime brief preserves the prompt-cache prefix (MUL-5377).
// Returns "" when the server could not resolve a display name.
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

// GitHubCLIAuthMode describes how `gh` CLI commands authenticate in the
// current Managed Bot turn so per-turn prompt instructions match the exact
// entrypoint and isolation behavior actually wired into the child process.
type GitHubCLIAuthMode string

const (
	// GitHubCLIAuthDefault emits only commit-authoring and PR-attribution rules
	// without advertising a managed `gh` relay entrypoint.
	GitHubCLIAuthDefault GitHubCLIAuthMode = ""
	// GitHubCLIAuthManagedProxy indicates that the daemon's dynamic per-repo
	// `gh` proxy is wired via MULTICA_GH_PATH and `multica gh` (supporting
	// on-demand multi-repo Bot tokens, personal local fallback, and PR sync).
	GitHubCLIAuthManagedProxy GitHubCLIAuthMode = "managed_proxy"
	// GitHubCLIAuthManagedRelay indicates that MULTICA_GH_PATH and `multica gh`
	// are provisioned with a daemon-minted Managed Bot GH_TOKEN for this turn.
	GitHubCLIAuthManagedRelay GitHubCLIAuthMode = "managed_relay"
	// GitHubCLIAuthCustomEnv indicates that the agent's explicit custom_env
	// supplies GitHub CLI credentials instead of the managed bot relay.
	GitHubCLIAuthCustomEnv GitHubCLIAuthMode = "custom_env"
	// GitHubCLIAuthUnavailable indicates that Managed Bot GH authentication is
	// unavailable for this turn (paused or token minting failed on a
	// cross-user/unattended task) and host GitHub credentials are isolated
	// fail-closed.
	GitHubCLIAuthUnavailable GitHubCLIAuthMode = "unavailable"
)

// BuildGitIdentityBlock renders per-turn Managed Bot Git identity instructions
// with default GitHub CLI guidance (no managed relay entrypoint).
func BuildGitIdentityBlock(mode, agentName, initiatorName, initiatorGitHubLogin, issueIdentifier, autopilotTitle string) string {
	return BuildGitIdentityBlockWithAuth(mode, agentName, initiatorName, initiatorGitHubLogin, issueIdentifier, autopilotTitle, GitHubCLIAuthDefault)
}

// BuildGitIdentityBlockWithAuth renders per-turn Managed Bot Git identity
// instructions matched to ghAuthMode so commits, PR attribution, and GitHub
// CLI entrypoint instructions stay consistent with the turn's actual runtime
// auth setup (MUL-10855, MUL-11662).
func BuildGitIdentityBlockWithAuth(mode, agentName, initiatorName, initiatorGitHubLogin, issueIdentifier, autopilotTitle string, ghAuthMode GitHubCLIAuthMode) string {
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
		// No "@": a GitHub mention subscribes the requester to the PR and emails
		// them on every later push and comment (MUL-12275).
		parts = append(parts, fmt.Sprintf("Requested by: %s", strings.TrimPrefix(login, "@")))
	} else if name := sanitizeNameForBriefMarkdown(initiatorName); name != "" {
		parts = append(parts, fmt.Sprintf("Requested by: %s", name))
	} else if title := sanitizeNameForBriefMarkdown(autopilotTitle); title != "" {
		parts = append(parts, fmt.Sprintf("Triggered by Autopilot: %s", title))
	}
	if ident := sanitizeNameForBriefMarkdown(issueIdentifier); ident != "" {
		parts = append(parts, fmt.Sprintf("Issue: %s", ident))
	}
	fmt.Fprintf(&b, "When creating a GitHub pull request, include this attribution line in the PR body: `%s`. Keep the requester's name without an `@`: a mention would email them on every later push and comment.", strings.Join(parts, " · "))
	switch ghAuthMode {
	case GitHubCLIAuthManagedProxy:
		fmt.Fprintf(&b, " For GitHub CLI commands, invoke `%s` (or `%s gh`) when `MULTICA_GH_PATH` is set so shell PATH changes cannot bypass the managed credential proxy. Operations outside connected GitHub App scope (such as creating a new repository, changing repository settings/secrets, or working on an unconnected repository) automatically fall back to local `gh` on personal local runtimes; when that happens, note in your reply that local `gh` identity was used.", multicaGHCommand(), multicaCLICommand())
	case GitHubCLIAuthManagedRelay:
		fmt.Fprintf(&b, " For GitHub CLI commands, invoke `%s` (or `%s gh`) so shell PATH changes cannot bypass the managed bot token.", multicaGHCommand(), multicaCLICommand())
	case GitHubCLIAuthCustomEnv:
		b.WriteString(" For GitHub CLI commands, invoke `gh` directly using this agent's configured environment credentials.")
	case GitHubCLIAuthUnavailable:
		b.WriteString(" Managed Bot GitHub CLI authentication is unavailable for this turn and host GitHub credentials are isolated; `gh` commands will not authenticate.")
	}
	b.WriteString("\n\n")
	return b.String()
}

// BuildConnectedAppsBlock renders a compact one-line Connected Apps index for
// fresh turns. Static MCP/CLI operating procedures live in MCP tool schemas,
// the cached Available Commands brief entry, and `multica-platform`
// `references/connected-apps.md` so per-turn messages stay concise and free of
// repeated boilerplate. Resumed turns with unchanged apps omit this block
// entirely (see BuildConnectedAppsDeltaBlock). Returns "" when no app resolves.
func BuildConnectedAppsBlock(apps []runtimeapps.ConnectedApp) string {
	entries, hasNotConnected, hasUnreachable, noGateway := formatConnectedAppEntries(apps)
	if len(entries) == 0 {
		return ""
	}
	var b strings.Builder
	b.WriteString("## Connected Apps\n\n")
	b.WriteString("Use only when the task requires them: ")
	b.WriteString(strings.Join(entries, "; "))
	b.WriteString(".\n")
	if hasUnreachable {
		b.WriteString("MCP-backed apps marked unavailable cannot be loaded by this runtime; say so in your reply if the task requires one.\n")
	}
	if hasNotConnected && !noGateway {
		b.WriteString("If the task requires a not-connected app, call `apps_request_connection` on `multica_apps` and end your turn.\n")
	}
	b.WriteString("\n")
	return b.String()
}

// BuildConnectedAppsDeltaBlock renders only the connected-app changes between a
// resumed session's previous turn and the current turn. Returns "" when the
// canonical app set is identical.
func BuildConnectedAppsDeltaBlock(prev, cur []runtimeapps.ConnectedApp) string {
	prevBySlug := indexConnectedAppsBySlug(prev)
	curBySlug := indexConnectedAppsBySlug(cur)

	if len(curBySlug) == 0 {
		if len(prevBySlug) == 0 {
			return ""
		}
		return "## Connected Apps\n\nUpdated: no external apps are attached to this run.\n\n"
	}
	if len(prevBySlug) == 0 {
		return BuildConnectedAppsBlock(cur)
	}

	var changed []runtimeapps.ConnectedApp
	changedHints := make(map[string]string)
	for _, app := range cur {
		slug := sanitizeBriefCodeToken(app.ToolkitSlug)
		if slug == "" {
			continue
		}
		old, existed := prevBySlug[slug]
		if !existed || !connectedAppBriefEqual(old, app) {
			changed = append(changed, app)
			if existed && connectedAppOnlyPolicyChanged(old, app) {
				if app.Provider == "multica_cli" && len(app.CLIDomains) > 0 {
					domains := normalizedCLIDomains(app.CLIDomains)
					changedHints[slug] = "permissions updated: " + strings.Join(domains, ", ")
				} else {
					changedHints[slug] = "permissions updated"
				}
			}
		}
	}
	var removed []string
	for _, app := range prev {
		slug := sanitizeBriefCodeToken(app.ToolkitSlug)
		if slug == "" {
			continue
		}
		if _, exists := curBySlug[slug]; !exists {
			removed = append(removed, slug)
		}
	}
	if len(changed) == 0 && len(removed) == 0 {
		return ""
	}

	entries, hasNotConnected, hasUnreachable, noGateway := formatConnectedAppEntriesWithHints(changed, changedHints)
	var b strings.Builder
	b.WriteString("## Connected Apps\n\nUpdated: ")
	var parts []string
	if len(entries) > 0 {
		parts = append(parts, strings.Join(entries, "; "))
	}
	if len(removed) > 0 {
		parts = append(parts, "removed `"+strings.Join(removed, "`, `")+"`")
	}
	b.WriteString(strings.Join(parts, "; "))
	b.WriteString(".\n")
	if hasUnreachable {
		b.WriteString("MCP-backed apps marked unavailable cannot be loaded by this runtime; say so in your reply if the task requires one.\n")
	}
	if hasNotConnected && !noGateway {
		b.WriteString("If the task requires a not-connected app, call `apps_request_connection` on `multica_apps` and end your turn.\n")
	}
	b.WriteString("\n")
	return b.String()
}

func indexConnectedAppsBySlug(apps []runtimeapps.ConnectedApp) map[string]runtimeapps.ConnectedApp {
	out := make(map[string]runtimeapps.ConnectedApp, len(apps))
	for _, app := range apps {
		slug := sanitizeBriefCodeToken(app.ToolkitSlug)
		if slug == "" || sanitizeBriefCodeToken(app.ServerName) == "" {
			continue
		}
		out[slug] = app
	}
	return out
}

func connectedAppBriefEqual(a, b runtimeapps.ConnectedApp) bool {
	return a.Provider == b.Provider &&
		a.ServerName == b.ServerName &&
		a.ToolkitSlug == b.ToolkitSlug &&
		a.ToolkitName == b.ToolkitName &&
		a.AccountScope == b.AccountScope &&
		a.Level == b.Level &&
		a.AccountStatus == b.AccountStatus &&
		a.PolicyDigest == b.PolicyDigest &&
		slices.Equal(normalizedCLIDomains(a.CLIDomains), normalizedCLIDomains(b.CLIDomains)) &&
		a.MCPUnavailable == b.MCPUnavailable &&
		a.CLIProxyUnavailable == b.CLIProxyUnavailable &&
		a.CLIBinaryMissing == b.CLIBinaryMissing
}

func connectedAppOnlyPolicyChanged(a, b runtimeapps.ConnectedApp) bool {
	return a.Provider == b.Provider &&
		a.ServerName == b.ServerName &&
		a.ToolkitSlug == b.ToolkitSlug &&
		a.AccountScope == b.AccountScope &&
		a.Level == b.Level &&
		a.AccountStatus == b.AccountStatus &&
		a.MCPUnavailable == b.MCPUnavailable &&
		a.CLIProxyUnavailable == b.CLIProxyUnavailable &&
		a.CLIBinaryMissing == b.CLIBinaryMissing &&
		(a.PolicyDigest != b.PolicyDigest || !slices.Equal(normalizedCLIDomains(a.CLIDomains), normalizedCLIDomains(b.CLIDomains)))
}

func normalizedCLIDomains(raw []string) []string {
	if len(raw) == 0 {
		return nil
	}
	out := make([]string, 0, len(raw))
	for _, item := range raw {
		if tok := sanitizeBriefCodeToken(item); tok != "" {
			out = append(out, tok)
		}
	}
	sort.Strings(out)
	return slices.Compact(out)
}

func formatConnectedAppEntries(apps []runtimeapps.ConnectedApp) (entries []string, hasNotConnected, hasUnreachable, noGateway bool) {
	return formatConnectedAppEntriesWithHints(apps, nil)
}

func formatConnectedAppEntriesWithHints(apps []runtimeapps.ConnectedApp, deltaHints map[string]string) (entries []string, hasNotConnected, hasUnreachable, noGateway bool) {
	if len(apps) == 0 {
		return nil, false, false, false
	}
	entries = make([]string, 0, len(apps))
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
		if app.MCPUnavailable {
			noGateway = true
			if app.Provider != "multica_cli" {
				hasUnreachable = true
				entries = append(entries, fmt.Sprintf("%s (`%s`, unavailable: no managed MCP)", name, toolkitSlug))
				continue
			}
		}

		var attrs []string
		attrs = append(attrs, "`"+toolkitSlug+"`")
		switch app.AccountScope {
		case "team":
			attrs = append(attrs, "team")
		case "personal":
			attrs = append(attrs, "personal")
		}
		switch app.Level {
		case "read":
			attrs = append(attrs, "read-only")
		case "write", "confirm_writes":
			attrs = append(attrs, "write")
		}

		switch app.Provider {
		case "multica_cli":
			switch {
			case app.AccountStatus == "not_connected" && app.MCPUnavailable:
				attrs = append(attrs, "not connected — if the task needs it, ask the triggerer to connect it in Multica and end your turn")
			case app.AccountStatus == "not_connected":
				hasNotConnected = true
				attrs = append(attrs, "not connected")
			case app.CLIProxyUnavailable:
				attrs = append(attrs, "CLI proxy unavailable — do not run raw `lark-cli` from `PATH`")
			case app.CLIBinaryMissing:
				attrs = append(attrs, "CLI binary missing — do not run raw `lark-cli` from `PATH`; run `multica daemon ensure-lark-cli` or set `MULTICA_LARK_CLI_PATH`")
			default:
				attrs = append(attrs, "CLI `multica app "+toolkitSlug+"`")
			}
		case "multica", "multica_remote":
			if app.AccountStatus == "not_connected" {
				hasNotConnected = true
				attrs = append(attrs, "not connected")
			}
			attrs = append(attrs, "MCP `"+serverName+"`")
		default:
			attrs = append(attrs, "MCP `"+serverName+"`")
		}

		if hint := deltaHints[toolkitSlug]; hint != "" {
			attrs = append(attrs, hint)
		}

		entries = append(entries, fmt.Sprintf("%s (%s)", name, strings.Join(attrs, ", ")))
	}
	return entries, hasNotConnected, hasUnreachable, noGateway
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

func multicaCLICommand() string {
	if runtimeGOOS == "windows" {
		return `& "$env:MULTICA_CLI_PATH"`
	}
	return `"$MULTICA_CLI_PATH"`
}

func multicaGHCommand() string {
	if runtimeGOOS == "windows" {
		return `& "$env:MULTICA_GH_PATH"`
	}
	return `"$MULTICA_GH_PATH"`
}

// SessionContinuityNotice variants describe missing provider working memory.
// Issue discussion remains in issue comments; chat transcripts are recoverable
// through history commands when SurfacePersistsTranscript says they are stored.
// Only the unrecoverable variant requires telling the user discussion is lost.
//
// The server may resume an older session, so do not claim every earlier turn is
// gone or that the run is necessarily fresh. Emit this run-specific notice in
// the user message to preserve the stable brief's prompt-cache prefix.
const SessionContinuityNoticeIssue = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The issue and its full comment history are unaffected — that record is the authoritative version of this conversation, and reading it (which your workflow already requires) reconstructs it. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it, and do not claim continuity the record cannot back up. Do not open your reply by announcing this — raise it only where it actually matters, such as when the user refers to reasoning you never wrote down.\n\n"

const SessionContinuityNoticeChannelHistory = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The channel conversation itself is unaffected — read it back with `multica chat history` / `multica chat thread` before acting, and treat what you find there as the authoritative version. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it. Do not open your reply by announcing this — raise it only where it actually matters.\n\n"

const SessionContinuityNoticeChatTranscript = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that provider session could not be restored, and this run does not continue it. The conversation itself is unaffected — Multica stored it, and you can read it back with `multica chat history` before acting; treat what you find there as the authoritative version. What is gone is your own working memory from the turns that did not come back: what you already tried, what you ruled out, and how far you had got. Re-derive what you need instead of assuming it. Do not open your reply by announcing this — raise it only where it actually matters.\n\n"

// SessionContinuityNoticeUnrecoverable is the defensive fallback for a surface
// whose conversation Multica never stored and cannot read back. Every current
// chat surface (web chat, Feishu, WeCom, DingTalk, Slack) persists a transcript
// that `multica chat history` can fetch, so no surface routes here today — it
// exists so a future channel that stores no transcript degrades to an honest
// "this is a new session" instead of silently pretending continuity. Unlike the
// readable variants it scripts the user-facing disclosure, because here the
// loss is real and the user must hear it.
const SessionContinuityNoticeUnrecoverable = "## Session Continuity Notice\n\n" +
	"This run was meant to continue an earlier conversation, but that session's context could NOT be restored — you are starting fresh with no memory of the previous turns. That history is not readable from anywhere now: there is no command that fetches it, and only the context already in this message survives. **When you reply, tell the user up front (one short sentence) that the previous conversation context was unavailable and this is a new session**, so they understand why the thread did not carry over.\n\n"
