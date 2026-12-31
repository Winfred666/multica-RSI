package sopfailure

import (
	"strings"
	"testing"
)

func TestSOPFailureComment(t *testing.T) {
	source := "https://github.com/example/project/blob/" + strings.Repeat("a", 40) + "/steps/check.py#L42"
	for _, tc := range []struct{ raw, want string }{
		{Report{State: "review", Action: "accept", Source: source, Message: "Already closed."}.Encode(),
			"`review` · `accept` · [check.py:42](" + source + ")  \nAlready closed."},
		{Report{Action: "submit", Message: "Invalid change.\nRetry with --patch private"}.Encode(), "`submit`  \nInvalid change."},
		{Report{State: "ready\nsecret", Source: "file:///private/step.py", Message: "Check failed."}.Encode(), "Check failed."},
		{Report{Message: "File missing"}.Encode(), "File missing"},
		{Report{Message: "Missing build_[REDACTED].json"}.Encode(), "Missing build_[REDACTED].json"},
		{prefix + `{"state":"review","message":"Run git status."}`, "`review`  \nSoP command failed."},
		{prefix + `{"message":"Synthetic raw output.","public_message":"File missing"}`, "File missing"},
		{prefix + `{"message":"git status"}`, "SoP command failed."},
		{prefix + `{"public_message":{"raw":"secret"}}`, "SoP command failed."},
		{prefix + `{"message":"incomplete"`, "SoP command failed."},
		{"SoP command failed: exit status 1\nraw output", "SoP command failed."},
		{"daemon restarted while task was in flight", "daemon restarted while task was in flight"},
	} {
		if got := Comment(tc.raw); got != tc.want {
			t.Errorf("Comment(%q) = %q, want %q", tc.raw, got, tc.want)
		}
	}
}
