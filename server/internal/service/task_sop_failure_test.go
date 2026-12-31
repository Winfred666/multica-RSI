package service

import (
	"strings"
	"testing"

	"github.com/multica-ai/multica/server/internal/cli/sopfailure"
	"github.com/multica-ai/multica/server/internal/testutil"
	"github.com/multica-ai/multica/server/internal/util"
	db "github.com/multica-ai/multica/server/pkg/db/generated"
	"github.com/multica-ai/multica/server/pkg/redact"
)

func TestSOPFailureReplies(t *testing.T) {
	ctx := t.Context()
	f, svc := seedDelegatedFailureFixture(t)
	fx := testutil.New(f.pool, f.workspaceID, f.userID)
	trigger := fx.Comment(t, f.workerIssue, "Synthetic answer")
	message := "Rejected ghp_" + strings.Repeat("x", 36)
	report := sopfailure.Report{State: "review", Action: "publish", Message: message}.Encode()
	want := "`review` · `publish`  \n" + redact.Text(message)
	if strings.Contains(want, "ghp_") {
		t.Fatal("expected a redacted test secret")
	}
	for _, tc := range []struct {
		name, kind, diagnostic, expected string
		swept                            bool
	}{
		{"terminal", "remote_sop", report, want, false},
		{"swept", "remote_sop", report, want, true},
		{"old terminal", "remote_sop", `SoP failure: {"action":"submit","message":"git status."}`, "`submit`  \nSoP command failed.", false},
		{"old swept", "remote_sop", `SoP failure: {"message":"Synthetic raw output."}`, "SoP command failed.", true},
		{"unstructured", "remote_sop", "raw\n--value private", "SoP command failed.", true},
		{"ordinary", "issue", "ordinary\n" + message, "ordinary\n" + redact.Text(message), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			cols := testutil.Cols{"runtime_id": f.runtimeID, "issue_id": f.workerIssue, "status": "running",
				"attempt": 1, "max_attempts": 1, "trigger_comment_id": trigger,
				"context": `{"type":"` + tc.kind + `"}`}
			if tc.swept {
				cols["status"], cols["error"], cols["completed_at"] = "failed", tc.diagnostic, testutil.Raw("now()")
			}
			id := util.MustParseUUID(fx.Task(t, f.worker, cols))
			if tc.swept {
				task, err := svc.Queries.GetAgentTask(ctx, id)
				if err != nil {
					t.Fatal(err)
				}
				svc.HandleFailedTasks(ctx, []db.AgentTaskQueue{task})
			} else if _, err := svc.FailTask(ctx, id, tc.diagnostic, "", "", "", "agent_error", false, "", ""); err != nil {
				t.Fatal(err)
			}
			var got string
			if err := f.pool.QueryRow(ctx, `SELECT content FROM comment WHERE issue_id=$1 AND parent_id=$2 AND source_task_id=$3 AND type='system'`, f.workerIssue, trigger, id).Scan(&got); err != nil {
				t.Fatal(err)
			}
			if got != tc.expected {
				t.Errorf("posted %q, want %q", got, tc.expected)
			}
		})
	}
}
