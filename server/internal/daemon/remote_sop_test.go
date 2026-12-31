package daemon

import (
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/multica-ai/multica/server/internal/cli/sopfailure"
)

func remoteSOPTestToken(t *testing.T) string {
	return "mat_" + t.Name()
}

func TestRemoteSOPTaskDeliveryRunsTargetCLI(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX executable fixture")
	}
	for _, mode := range []string{"complete", "fail", "unstructured"} {
		t.Run(mode, func(t *testing.T) {
			terminal := mode
			if mode == "unstructured" {
				terminal = "fail"
			}
			binary := filepath.Join(t.TempDir(), "multica")
			original := resolveSelfExecutable
			resolveSelfExecutable = func() (string, error) { return binary, nil }
			t.Cleanup(func() { resolveSelfExecutable = original })
			t.Setenv("FIXTURE_TERMINAL", mode)
			t.Setenv("FIXTURE_TASK_AUTH", remoteSOPTestToken(t))
			writeTestExecutable(t, binary, []byte(`#!/usr/bin/env python3
import os, sys
assert sys.argv[1:] == ['sop', 'run', 'inspect', '--help', 'two words', '', '$(literal)']
assert os.environ['MULTICA_AGENT_ID'] == 'assignee'
assert os.environ['MULTICA_ISSUE_ID'] == 'issue'
assert os.environ['MULTICA_COMMENT_ID'] == 'answer'
assert os.environ['MULTICA_WORKSPACE_ID'] == 'workspace'
assert os.environ['MULTICA_TOKEN'] == os.environ['FIXTURE_TASK_AUTH']
assert os.environ['MULTICA_TASK_ID'] == 'task'
assert os.path.isfile(os.path.join(os.environ['MULTICA_SOP_SKILL_ROOTS'], 'inspect', 'rules.md'))
print(os.getcwd())
print('stderr text', file=sys.stderr)
if os.environ['FIXTURE_TERMINAL'] == 'fail':
    with open(os.environ['MULTICA_SOP_FAILURE_FILE'], 'w') as f:
        f.write('{"state":"review","action":"reject","message":"private stdout","public_message":"Already closed."}')
sys.exit(0 if os.environ['FIXTURE_TERMINAL'] == 'complete' else 7)
`))
			cwd := t.TempDir()
			task := Task{ID: "task", AgentID: "assignee", RuntimeID: "runtime", IssueID: "issue", WorkspaceID: "workspace", PriorWorkDir: t.TempDir(), AuthToken: remoteSOPTestToken(t), Agent: &AgentData{ID: "assignee", SkillRefs: []SkillRefData{skillRefFromBundle(makeResolvableSkillBundle("inspect"))}},
				Kind: "remote_sop", TriggerCommentID: "answer", TriggerThreadID: "thread-root", TriggerCommentContent: `!sop-remote inspect {"args":["--help","two words","","$(literal)"]}`}
			var calls []string
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls = append(calls, r.URL.Path)
				switch r.URL.Path {
				case "/api/daemon/runtimes/runtime/tasks/claim":
					_ = json.NewEncoder(w).Encode(map[string]any{"task": task})
				case "/api/daemon/runtimes/runtime/tasks/task/skill-bundles/resolve":
					_ = json.NewEncoder(w).Encode(map[string]any{"bundles": []SkillData{makeResolvableSkillBundle("inspect")}})
					return
				case "/api/issues/issue":
					state, _ := json.Marshal(map[string]string{"workdir": cwd})
					_ = json.NewEncoder(w).Encode(map[string]any{"metadata": map[string]any{"sop.inspect": string(state), "count": 7, "approved": true}})
					return
				case "/api/daemon/tasks/task/fail":
					var body struct {
						Error string `json:"error"`
					}
					_ = json.NewDecoder(r.Body).Decode(&body)
					want := sopfailure.Report{}
					if mode == "fail" {
						want = sopfailure.Report{State: "review", Action: "reject", Message: "Already closed."}
					}
					if terminal != "fail" || body.Error != want.Encode() {
						t.Errorf("expected no raw output in the terminal failure, got %q", body.Error)
					}
				case "/api/daemon/tasks/task/messages":
					var batch struct {
						Messages []TaskMessageData `json:"messages"`
					}
					_ = json.NewDecoder(r.Body).Decode(&batch)
					if len(batch.Messages) != 2 || batch.Messages[0].Seq != 1 || batch.Messages[1].CallID != "answer" || !strings.Contains(batch.Messages[1].Output, cwd) || !strings.Contains(batch.Messages[1].Output, "stderr text") {
						t.Errorf("messages=%+v", batch.Messages)
					}
				case "/api/comments/answer/keep-replies":
					if terminal != "complete" || r.Method != "DELETE" || calls[len(calls)-2] != "/api/daemon/tasks/task/complete" ||
						r.Header.Get("Authorization") != "Bearer "+t.Name() || r.Header.Get("X-Workspace-ID") != "workspace" {
						t.Error("answer must be consumed only after successful completion")
					}
				case "/api/daemon/tasks/task/start", "/api/daemon/tasks/task/progress", "/api/daemon/tasks/task/complete", "/api/daemon/tasks/task/status":
				default:
					t.Errorf("unexpected API (poll or model): %s", r.URL.Path)
				}
				_, _ = w.Write([]byte(`{"status":"running"}`))
			}))
			defer server.Close()
			d := &Daemon{skillCache: NewSkillBundleCache(t.TempDir()), client: NewClient(server.URL), logger: slog.New(slog.NewTextHandler(io.Discard, nil)), activeEnvRoots: map[string]int{}, runtimeIndex: map[string]Runtime{"runtime": {Provider: "no-model"}}, cfg: Config{ServerBaseURL: server.URL, WorkspacesRoot: t.TempDir()}}
			d.client.SetToken(t.Name())
			d.runner = taskRunnerFunc(d.runTask)
			d.handleHeartbeatActions(t.Context(), "runtime", &HeartbeatResponse{})
			claimed, err := d.client.ClaimTask(t.Context(), "runtime")
			if err != nil {
				t.Fatal(err)
			}
			d.handleTask(t.Context(), *claimed, newTestTaskSlot(0))
			last := "/api/daemon/tasks/task/" + terminal
			if terminal == "complete" {
				last = "/api/comments/answer/keep-replies"
			}
			if calls[0] != "/api/daemon/runtimes/runtime/tasks/claim" || calls[1] != "/api/daemon/runtimes/runtime/tasks/task/skill-bundles/resolve" || calls[2] != "/api/daemon/tasks/task/start" || calls[len(calls)-1] != last {
				t.Fatalf("ordinary task lifecycle: %v", calls)
			}
		})
	}
}

func TestRemoteSOPRejectsAnAnswerToAnEarlierQuestion(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		state := `{"workdir":"/unused","questionnaire":{"que_comment_id":"current"}}`
		_ = json.NewEncoder(w).Encode(map[string]any{"metadata": map[string]string{"sop.inspect": state}})
	}))
	defer server.Close()
	d := &Daemon{cfg: Config{ServerBaseURL: server.URL}}
	task := Task{ID: "task", AuthToken: remoteSOPTestToken(t), IssueID: "issue", WorkspaceID: "workspace", TriggerCommentContent: `!sop-remote inspect {"args":["approve"],"que_comment_id":"earlier"}`}
	if _, _, err := d.runRemoteSOP(t.Context(), task, &sopfailure.Report{}); err == nil || !strings.Contains(err.Error(), "no longer active") {
		t.Fatalf("stale gate error: %v", err)
	}
}
