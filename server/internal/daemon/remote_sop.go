package daemon

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/multica-ai/multica/server/internal/cli"
	"github.com/multica-ai/multica/server/internal/cli/sopfailure"
	"github.com/multica-ai/multica/server/internal/daemon/execenv"
)

func (d *Daemon) executeRemoteSOP(ctx context.Context, task Task) (TaskResult, error) {
	if _, err := d.client.StartTask(ctx, task); err != nil {
		return TaskResult{}, err
	}
	var failure sopfailure.Report
	output, code, err := d.runRemoteSOP(ctx, task, &failure)
	diagnostic := ""
	if err != nil {
		diagnostic = err.Error()
	}
	result := TaskMessageData{Seq: 2, CallID: task.TriggerCommentID, Type: "tool_result", Tool: "remote-sop", Output: output, Content: diagnostic, Input: map[string]any{"exit_code": code}, CreatedAt: time.Now().UTC()}

	if _, err := d.client.ReportTaskMessages(ctx, task.ID, []TaskMessageData{{Seq: 1, CallID: task.TriggerCommentID, Type: "tool_use", Tool: "remote-sop", Content: task.TriggerCommentContent, CreatedAt: time.Now().UTC()}, result}, 0); err != nil {
		d.logger.Error("remote SOP result failed", "task_id", task.ID, "error", err)
	}
	// The terminal failure callback posts one redacted reply to the command.
	if err != nil {
		cause := fmt.Errorf("SoP command failed: %w\n%s", err, strings.TrimSpace(output))
		return TaskResult{Status: "failed", Comment: failure.Encode(), FailureReason: taskRunFailureReason(cause)}, nil
	}
	return TaskResult{Status: "completed"}, nil
}

type remoteSOPCommand struct {
	Args       []string `json:"args"`
	QuestionID string   `json:"que_comment_id"`
}

func (d *Daemon) runRemoteSOP(ctx context.Context, task Task, failure *sopfailure.Report) (string, int, error) {
	token, err := taskScopedAuthToken(task)
	if err != nil {
		return "", 1, err
	}
	text, ok := strings.CutPrefix(strings.TrimSpace(task.TriggerCommentContent), "!sop-remote ")
	name, payload, found := strings.Cut(strings.TrimSpace(text), " ")
	var command remoteSOPCommand
	if !ok || !found || json.Unmarshal([]byte(payload), &command) != nil || command.Args == nil {
		return "", 1, fmt.Errorf("expected !sop-remote <name> with a JSON args array")
	}
	var issue struct {
		Metadata map[string]any `json:"metadata"`
	}
	client := cli.NewAPIClient(d.cfg.ServerBaseURL, task.WorkspaceID, token)
	if err := client.GetJSON(ctx, "/api/issues/"+url.PathEscape(remoteSOPIssue(task, command)), &issue); err != nil {
		return "", 1, err
	}
	var state struct {
		Status        string `json:"status"`
		WorkDir       string `json:"workdir"`
		Questionnaire struct {
			ID string `json:"que_comment_id"`
		} `json:"questionnaire"`
	}
	raw, _ := issue.Metadata["sop."+name].(string)
	if raw == "" {
		return "", 1, fmt.Errorf("no active SoP named %q on this issue", name)
	}
	if err := json.Unmarshal([]byte(raw), &state); err != nil {
		return "", 1, fmt.Errorf("read SoP state: %w", err)
	}
	failure.State = state.Status
	if command.QuestionID != "" && command.QuestionID != state.Questionnaire.ID {
		failure.Message = "this SoP question is no longer active"
		return "", 1, errors.New(failure.Message)
	}
	if state.WorkDir == "" {
		failure.Message = "remote SOP requires the target working directory"
		return "", 1, errors.New(failure.Message)
	}
	// Use the same CLI as the running daemon for both the engine and its
	// callbacks. The controller is a task and must never receive the daemon PAT.
	binary, err := resolveSelfExecutable()
	if err != nil {
		return "", 1, err
	}
	configDir, err := os.MkdirTemp("", "multica-sop-")
	if err != nil {
		return "", 1, err
	}
	defer os.RemoveAll(configDir)
	skillsDir := filepath.Join(configDir, "skills")
	if task.Agent != nil && len(task.Agent.Skills) > 0 {
		if err := execenv.WriteTaskSkills(skillsDir, convertSkillsForEnv(task.Agent.Skills)); err != nil {
			return "", 1, err
		}
	}
	failureFile := filepath.Join(configDir, "failure.json")
	process := exec.CommandContext(ctx, binary, append([]string{"sop", "run", name}, command.Args...)...)
	process.Dir = state.WorkDir
	process.Env = append(os.Environ(), "MULTICA_AGENT_ID="+task.AgentID, "MULTICA_TASK_ID="+task.ID,
		"MULTICA_ISSUE_ID="+task.IssueID, "MULTICA_WORKSPACE_ID="+task.WorkspaceID,
		"MULTICA_SOP_FAILURE_FILE="+failureFile,
		"MULTICA_COMMENT_ID="+task.TriggerCommentID, "MULTICA_CLI_PATH="+binary,
		cli.TaskConfigRootEnv+"="+configDir, "MULTICA_SOP_SKILL_ROOTS="+skillsDir,
		"PATH="+filepath.Dir(binary)+string(os.PathListSeparator)+os.Getenv("PATH"),
		"MULTICA_TOKEN="+token, "MULTICA_SERVER_URL="+d.cfg.ServerBaseURL)
	output, err := process.CombinedOutput()
	code := 0
	if err != nil {
		code = 1
		if data, readErr := os.ReadFile(failureFile); readErr == nil {
			report := *failure
			if json.Unmarshal(data, &report) == nil {
				*failure = report
			}
		}
		if process.ProcessState != nil && process.ProcessState.ExitCode() > 0 {
			code = process.ProcessState.ExitCode()
		}
	}
	return string(output), code, err
}

func remoteSOPIssue(task Task, command remoteSOPCommand) string {
	issue := task.IssueID
	for i, arg := range command.Args {
		if arg == "--issue" && i+1 < len(command.Args) {
			issue = command.Args[i+1]
		}
		if strings.HasPrefix(arg, "--issue=") {
			issue = strings.TrimPrefix(arg, "--issue=")
		}
	}
	return issue
}

func (d *Daemon) cleanRemoteSOPAnswer(ctx context.Context, task Task) error {
	client := cli.NewAPIClient(d.cfg.ServerBaseURL, task.WorkspaceID, d.client.token)
	return client.DeleteJSON(ctx, "/api/comments/"+url.PathEscape(task.TriggerCommentID)+"/keep-replies")
}
