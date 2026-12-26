package handler

import (
	"bytes"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgtype"
	"github.com/multica-ai/multica/server/internal/service"
	"github.com/multica-ai/multica/server/internal/testutil"
)

func TestIssueArtifactAttachment(t *testing.T) {
	store := &mockStorage{}
	original := testHandler.Storage
	testHandler.Storage = store
	t.Cleanup(func() { testHandler.Storage = original })
	issue := dbfx.Issue(t, "Review")
	agent := handlerTestAgentID(t)
	t.Cleanup(func() { cleanupChildDoneIssue(issue) })
	rule := createRule(t, issue, agent, pgtype.UUID{}, service.WakeupInput{
		Instruction: "Check uploaded files", Kind: "event", Mode: "continuous", EventTypes: []string{"attachment.attached"},
	})
	upload := func(actor, issueID, name, text string, fields map[string]string, status int) AttachmentResponse {
		t.Helper()
		var body bytes.Buffer
		writer := multipart.NewWriter(&body)
		writer.WriteField("issue_id", issueID)
		for k, v := range fields {
			writer.WriteField(k, v)
		}
		part, err := writer.CreateFormFile("file", name)
		if err != nil {
			t.Fatal(err)
		}
		part.Write([]byte(text))
		writer.Close()
		req := httptest.NewRequest(http.MethodPost, "/api/upload-file", &body)
		req.Header.Set("Content-Type", writer.FormDataContentType())
		req.Header.Set("X-Workspace-ID", testWorkspaceID)
		if actor == agent {
			req.Header.Set("X-Actor-Source", "task_token")
			req.Header.Set("X-Agent-ID", agent)
			actor = testUserID
		}
		req.Header.Set("X-User-ID", actor)
		resp := testutil.Call(t, testHandler.UploadFile, req).Want(status)
		var att AttachmentResponse
		if status == http.StatusOK {
			resp.JSON(&att)
		}
		return att
	}
	content := func(id string) string {
		req := withURLParam(newRequest(http.MethodGet, "/api/attachments/"+id+"/content", nil), "id", id)
		return testutil.Call(t, testHandler.GetAttachmentContent, req).Want(http.StatusOK).Text()
	}
	inventory := func() []AttachmentResponse {
		var rows []AttachmentResponse
		req := withURLParam(newRequest(http.MethodGet, "/api/issues/"+issue+"/attachments", nil), "id", issue)
		testutil.Call(t, testHandler.ListAttachments, req).Want(http.StatusOK).JSON(&rows)
		return rows
	}
	const name = "review.html"
	replace := map[string]string{"issue_artifact": "replace"}
	first := upload(testUserID, issue, name, "<p>draft</p>", replace, http.StatusOK)
	second := upload(agent, issue, name, "<p>revised</p>", replace, http.StatusOK)
	if first.ArtifactRevision != 1 || second.ArtifactRevision != 2 || first.ID != second.ID ||
		first.MarkdownURL != second.MarkdownURL || first.MarkdownURL != "/api/attachments/"+first.ID+"/download" ||
		first.UploaderID != testUserID || first.UploaderType != "member" || second.UploaderID != agent || second.UploaderType != "agent" ||
		second.CommentID != nil || content(first.ID) != "<p>revised</p>" || len(store.files) != 1 {
		t.Fatalf("replacement: %+v -> %+v, objects %d", first, second, len(store.files))
	}
	if rows := inventory(); len(rows) != 1 || rows[0].ID != first.ID || rows[0].ArtifactRevision != 2 || rows[0].UploaderID != agent {
		t.Fatalf("expected one current review: %+v", rows)
	}
	var detail IssueResponse
	get := withURLParam(newRequest(http.MethodGet, "/api/issues/"+issue, nil), "id", issue)
	testutil.Call(t, testHandler.GetIssue, get).Want(http.StatusOK).JSON(&detail)
	if len(detail.Attachments) != 1 || detail.Attachments[0].ID != first.ID || detail.Attachments[0].ArtifactRevision != 2 {
		t.Fatalf("issue detail lost the live deliverable: %+v", detail.Attachments)
	}
	createCommentWithAttachment(t, testHandler, issue, first.ID).Want(http.StatusConflict)
	if dbfx.Count(t, "SELECT count(*) FROM issue_wakeup_receipt WHERE wakeup_id=$1", rule) != 0 ||
		dbfx.Count(t, "SELECT count(*) FROM comment WHERE issue_id=$1", issue) != 0 {
		t.Fatal("replacement created a wakeup or comment")
	}
	snapshot := upload(testUserID, issue, name, "approved", nil, http.StatusOK)
	createCommentWithAttachment(t, testHandler, issue, snapshot.ID).Want(http.StatusCreated)
	separate := upload(testUserID, dbfx.Issue(t, "another issue"), name, "new", replace, http.StatusOK)
	last := upload(testUserID, issue, name, "<p>done</p>", replace, http.StatusOK)
	if last.ID != first.ID || last.ArtifactRevision != 3 || snapshot.ArtifactRevision != 0 ||
		content(first.ID) != "<p>done</p>" || content(snapshot.ID) != "approved" || content(separate.ID) != "new" {
		t.Fatal("artifact crossed an issue or snapshot boundary")
	}

	const diagram = "review-state.html"
	keyed := map[string]string{"issue_artifact": "replace", "artifact_key": "start"}
	originalDiagram := upload(testUserID, issue, diagram, "start", keyed, http.StatusOK)
	repeated := upload(agent, issue, diagram, "ignored", keyed, http.StatusOK)
	if repeated.ID != originalDiagram.ID || repeated.ArtifactRevision != 1 || repeated.ArtifactKey != "start" ||
		repeated.UploaderID != testUserID || content(repeated.ID) != "start" || len(store.files) != 4 {
		t.Fatalf("repeated publication wrote a new diagram: %+v", repeated)
	}
	keyed["artifact_key"] = "finish"
	updated := upload(agent, issue, diagram, "done", keyed, http.StatusOK)
	if updated.ID != originalDiagram.ID || updated.ArtifactRevision != 2 || content(updated.ID) != "done" {
		t.Fatalf("diagram update: %+v", updated)
	}
	var diagramDetail IssueResponse
	diagramGet := withURLParam(newRequest(http.MethodGet, "/api/issues/"+issue, nil), "id", issue)
	testutil.Call(t, testHandler.GetIssue, diagramGet).Want(http.StatusOK).JSON(&diagramDetail)
	var liveDiagram AttachmentResponse
	for _, att := range diagramDetail.Attachments {
		if att.ID == originalDiagram.ID {
			liveDiagram = att
		}
	}
	if liveDiagram.ID != originalDiagram.ID || liveDiagram.ArtifactRevision != 2 {
		t.Fatalf("issue detail lost the live diagram: %+v", diagramDetail.Attachments)
	}
	if rows := inventory(); len(rows) != 3 || dbfx.Count(t, "SELECT count(*) FROM issue_wakeup_receipt WHERE wakeup_id=$1", rule) == 0 {
		t.Fatalf("inventory or ordinary attachment wakeup changed: %+v", rows)
	}

	photo := upload(testUserID, issue, "chart.jpg", string(testJPEG(t, 10, 20)), replace, http.StatusOK)
	edited := upload(testUserID, issue, "chart.jpg", string(testJPEG(t, 40, 30)), replace, http.StatusOK)
	if edited.ID != photo.ID || edited.Width == nil || *edited.Width != 40 || edited.Height == nil || *edited.Height != 30 {
		t.Fatalf("replacement dimensions: %+v", edited)
	}

	guest := newGuestFixture(t)
	upload(guest.guest, guest.sharedIssue, name, "guest", replace, http.StatusForbidden)
	upload(testUserID, "", name, "unbound", replace, http.StatusBadRequest)
	for _, field := range []string{"comment_id", "chat_session_id", "task_id"} {
		upload(testUserID, issue, name, "mixed", map[string]string{"issue_artifact": "replace", field: issue}, http.StatusBadRequest)
	}
	keyed["artifact_key"] = strings.Repeat("x", 65)
	upload(testUserID, issue, name, "invalid", keyed, http.StatusBadRequest)
}
