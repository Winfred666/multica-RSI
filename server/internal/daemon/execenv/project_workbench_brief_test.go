package execenv

import (
	"strings"
	"testing"
)

func TestWriteWorkflowChatIncludesProjectLeadContractOnlyForProjectMainChat(t *testing.T) {
	regular := mustRenderStartupPrompt(t, "codex", TaskContextForEnv{ChatSessionID: "chat"})
	if strings.Contains(regular, "Project Lead Agent Contract") {
		t.Fatal("regular chat brief should not include Project Lead Agent Contract")
	}
	for _, want := range []string{
		`multica chat search "<keywords>"`,
		`multica chat history --around <message_id>`,
	} {
		if !strings.Contains(regular, want) {
			t.Fatalf("regular chat brief missing %q:\n%s", want, regular)
		}
	}

	got := mustRenderStartupPrompt(t, "codex", TaskContextForEnv{ChatSessionID: "chat", IsProjectMainChat: true})
	for _, want := range []string{
		"Project Lead Agent Contract",
		"multica project edit-description",
		"mention://issue/",
		"multica chat wakeup create",
		"multica project checkin-silent",
		`multica chat search "<keywords>"`,
		`multica chat history --around <message_id>`,
	} {
		if !strings.Contains(got, want) {
			t.Fatalf("project main chat brief missing %q:\n%s", want, got)
		}
	}
}
