package daemon

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/multica-ai/multica/server/internal/cli"
	"github.com/multica-ai/multica/server/internal/daemon/execenv"
)

func (d *Daemon) executeRemoteSOP(ctx context.Context, task Task) (TaskResult, error) {
	// The server only resolves uncached skills while the task is preparing.
	if err := d.ensureTaskSkillBundles(ctx, &task); err != nil {
		d.reportRemoteSOPError(ctx, task, "", err)
		return TaskResult{}, err
	}
	if _, err := d.client.StartTask(ctx, task); err != nil {
		return TaskResult{}, err
	}
	output, code, err := d.runRemoteSOP(ctx, task)
	diagnostic := ""
	if err != nil {
		diagnostic = err.Error()
	}
	result := TaskMessageData{Seq: 2, CallID: task.TriggerCommentID, Type: "tool_result", Tool: "remote-sop", Output: output, Content: diagnostic, Input: map[string]any{"exit_code": code}, CreatedAt: time.Now().UTC()}
	if err != nil {
		d.reportRemoteSOPError(ctx, task, output, err)
	}

	if err := d.client.ReportTaskMessages(ctx, task.ID, []TaskMessageData{{Seq: 1, CallID: task.TriggerCommentID, Type: "tool_use", Tool: "remote-sop", Content: task.TriggerCommentContent, CreatedAt: time.Now().UTC()}, result}); err != nil {
		d.logger.Error("remote SOP result failed", "task_id", task.ID, "error", err)
	}
	return TaskResult{Status: "completed"}, err
}

func (d *Daemon) reportRemoteSOPError(ctx context.Context, task Task, output string, err error) {
	token, tokenErr := taskScopedAuthToken(task)
	if tokenErr != nil {
		return
	}
	client := cli.NewAPIClient(d.cfg.ServerBaseURL, task.WorkspaceID, token)
	if postErr := client.PostJSON(ctx, "/api/issues/"+url.PathEscape(task.IssueID)+"/comments", map[string]string{
		"parent_id": task.TriggerCommentID,
		"content":   "/note SoP command failed:\n" + output + "\n" + err.Error(),
	}, nil); postErr != nil {
		d.logger.Error("remote SOP exception comment failed", "task_id", task.ID, "error", postErr)
	}
}

type remoteSOPCommand struct {
	Args       []string `json:"args"`
	QuestionID string   `json:"que_comment_id"`
}

func (d *Daemon) runRemoteSOP(ctx context.Context, task Task) (string, int, error) {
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
	if command.QuestionID != "" && command.QuestionID != state.Questionnaire.ID {
		return "", 1, fmt.Errorf("this SoP question is no longer active")
	}
	if state.WorkDir == "" {
		return "", 1, fmt.Errorf("remote SOP requires the target working directory")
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
	process := exec.CommandContext(ctx, binary, append([]string{"sop", "run", name}, command.Args...)...)
	process.Dir = state.WorkDir
	process.Env = append(os.Environ(), "MULTICA_AGENT_ID="+task.AgentID, "MULTICA_TASK_ID="+task.ID,
		"MULTICA_ISSUE_ID="+task.IssueID, "MULTICA_WORKSPACE_ID="+task.WorkspaceID,
		"MULTICA_COMMENT_ID="+task.TriggerCommentID, "MULTICA_CLI_PATH="+binary,
		cli.TaskConfigRootEnv+"="+configDir, "MULTICA_SOP_SKILL_ROOTS="+skillsDir,
		"PATH="+filepath.Dir(binary)+string(os.PathListSeparator)+os.Getenv("PATH"),
		"MULTICA_TOKEN="+token, "MULTICA_SERVER_URL="+d.cfg.ServerBaseURL)
	output, err := process.CombinedOutput()
	code := 0
	if err != nil {
		code = 1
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
