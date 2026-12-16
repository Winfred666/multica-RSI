package handler

import (
	"context"
	"log/slog"
	"strings"

	db "github.com/multica-ai/multica/server/pkg/db/generated"
)

// The marker selects command delivery. Its name, payload and arguments belong
// to the daemon/CLI, and the original comment remains the execution input.
func isRemoteSOPComment(content string) bool {
	first, _, _ := strings.Cut(strings.TrimSpace(content), " ")
	return first == "!sop-remote"
}

func (h *Handler) triggerRemoteSOP(ctx context.Context, issue db.Issue, comment db.Comment, actorType, actorID, originator string) []CommentTriggerOutcome {
	outcome := CommentTriggerOutcome{TargetType: "agent", TargetID: uuidToString(issue.AssigneeID), Status: DispatchBlocked, ReasonCode: ReasonTargetUnavailable}
	if !issue.AssigneeType.Valid || issue.AssigneeType.String != "agent" {
		return []CommentTriggerOutcome{outcome}
	}
	agent, err := h.Queries.GetAgentInWorkspace(ctx, db.GetAgentInWorkspaceParams{ID: issue.AssigneeID, WorkspaceID: issue.WorkspaceID})
	if err == nil && h.canInvokeAgent(ctx, agent, actorType, actorID, originator, uuidToString(issue.WorkspaceID)) {
		if _, err := h.TaskService.EnqueueRemoteSOPTask(ctx, issue, comment.ID); err == nil {
			outcome.Status, outcome.ReasonCode = DispatchQueued, ReasonQueued
		} else {
			slog.Warn("remote SoP enqueue failed", "error", err, "comment_id", uuidToString(comment.ID))
			outcome.ReasonCode = ReasonInternalError
		}
	} else {
		outcome.ReasonCode = ReasonInvocationNotAllowed
	}
	return []CommentTriggerOutcome{outcome}
}
