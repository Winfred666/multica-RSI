package execenv

import (
	"strings"
	"testing"
)

func TestBuildCommentReplyInstructionsNaturalCompletion(t *testing.T) {
	saved := runtimeGOOS
	t.Cleanup(func() { runtimeGOOS = saved })
	for _, host := range []string{"linux", "darwin", "windows"} {
		runtimeGOOS = host
		for _, provider := range []string{"codex", "claude", "hermes", "pi", "opencode", "openclaw", "kimi", "reasonix", "kiro", "cursor"} {
			for _, leader := range []bool{false, true} {
				got := BuildCommentReplyInstructions(provider, "issue-id", "current-trigger", leader)
				for _, want := range []string{"Answer naturally", "Successful completion publishes", "issue-id under trigger comment current-trigger", "quiet/no_action", "leave the final response empty"} {
					if !strings.Contains(got, want) {
						t.Fatalf("%s/%s leader=%v: missing %q: %s", host, provider, leader, want, got)
					}
				}
				for _, banned := range []string{"reply.md", "--content-file", "multica issue comment add", "Remove-Item", "rm ./"} {
					if strings.Contains(got, banned) {
						t.Fatalf("%s/%s: forced posting %q: %s", host, provider, banned, got)
					}
				}
			}
		}
	}
	if got := BuildCommentReplyInstructions("pi", "issue-id", "", false); got != "" {
		t.Fatalf("no trigger: %q", got)
	}
}

// TestBuildDocCommentReplyInstructionsWindowsVariants pins the doc discussion
// reply (MUL-9933) to the issue reply's per-shell cookbook: PowerShell 5.1 has
// no `&&`, and a doc run gets no `## Comment Formatting` section, so the
// Windows text must carry the file-first rule itself and must not point at a
// section the brief does not have.
//
// Not parallel: mutates the package-level runtimeGOOS.
func TestBuildDocCommentReplyInstructionsWindowsVariants(t *testing.T) {
	saved := runtimeGOOS
	t.Cleanup(func() { runtimeGOOS = saved })

	const bash = "    multica doc comment add doc-1 --parent thread-1 --content-file ./reply.md --output table && rm ./reply.md\n"

	runtimeGOOS = "linux"
	got := BuildDocCommentReplyInstructions("doc-1", "thread-1")
	if !strings.Contains(got, bash) {
		t.Fatalf("non-Windows doc reply missing the gated command:\n%s", got)
	}
	if strings.Contains(got, "PowerShell") {
		t.Fatalf("non-Windows doc reply must not carry the PowerShell variant:\n%s", got)
	}

	runtimeGOOS = "windows"
	got = BuildDocCommentReplyInstructions("doc-1", "thread-1")
	for _, want := range []string{
		"PowerShell:\n\n    multica doc comment add doc-1 --parent thread-1 --content-file ./reply.md --output table\n    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n    Remove-Item ./reply.md\n",
		"Git Bash:\n\n" + bash,
		"never pipe via `--content-stdin`",
	} {
		if !strings.Contains(got, want) {
			t.Fatalf("Windows doc reply missing %q:\n%s", want, got)
		}
	}
	if strings.Contains(got, "Comment Formatting") {
		t.Fatalf("doc runs have no ## Comment Formatting section to point at:\n%s", got)
	}
}

func TestBuildWakeupReplyInstructions(t *testing.T) {
	for _, parent := range []string{"", "original"} {
		got := BuildWakeupReplyInstructions("issue-1", parent)
		if !strings.Contains(got, "issue-1") || !strings.Contains(got, parent) || strings.Contains(got, "reply.md") || strings.Count(got, IssueCompletionInstructions) != 1 {
			t.Fatalf("unexpected wakeup instructions: %s", got)
		}
	}
}
