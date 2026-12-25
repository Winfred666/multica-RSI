package handler

import (
	"bytes"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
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
	issue := dbfx.Issue(t, "workflow")
	t.Cleanup(func() { cleanupChildDoneIssue(issue) })
	rule := createRule(t, issue, handlerTestAgentID(t), pgtype.UUID{}, service.WakeupInput{
		Instruction: "Check uploaded files", Kind: "event", Mode: "continuous", EventTypes: []string{"attachment.attached"},
	})
	upload := func(user, issueID, name, text, kind string, status int) AttachmentResponse {
		t.Helper()
		var body bytes.Buffer
		writer := multipart.NewWriter(&body)
		writer.WriteField("issue_id", issueID)
		writer.WriteField("issue_artifact", kind)
		if kind != "" {
			writer.WriteField("artifact_key", text)
		}
		part, err := writer.CreateFormFile("file", name)
		if err != nil {
			t.Fatal(err)
		}
		part.Write([]byte("<!doctype html>" + text))
		writer.Close()
		req := httptest.NewRequest(http.MethodPost, "/api/upload-file", &body)
		req.Header.Set("Content-Type", writer.FormDataContentType())
		req.Header.Set("X-Workspace-ID", testWorkspaceID)
		req.Header.Set("X-User-ID", user)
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
	const name = "review-state.html"
	first := upload(testUserID, issue, name, "start", "sop-state", http.StatusOK)
	repeated := upload(testUserID, issue, name, "start", "sop-state", http.StatusOK)
	if repeated.ID != first.ID || repeated.ArtifactRevision != 1 || repeated.ArtifactKey != "start" || len(store.files) != 1 {
		t.Fatalf("repeated publication wrote a new diagram: %+v", repeated)
	}
	second := upload(testUserID, issue, name, "check", "sop-state", http.StatusOK)
	if first.ArtifactRevision != 1 || second.ArtifactRevision != 2 || first.ID != second.ID ||
		first.MarkdownURL != second.MarkdownURL || first.MarkdownURL == "" || second.CommentID != nil ||
		content(first.ID) != "<!doctype html>check" || len(store.files) != 1 {
		t.Fatalf("replacement: %+v -> %+v, objects %d", first, second, len(store.files))
	}
	var detail IssueResponse
	get := withURLParam(newRequest(http.MethodGet, "/api/issues/"+issue, nil), "id", issue)
	testutil.Call(t, testHandler.GetIssue, get).Want(http.StatusOK).JSON(&detail)
	if len(detail.Attachments) != 1 || detail.Attachments[0].ID != first.ID || detail.Attachments[0].ArtifactRevision != 2 {
		t.Fatalf("issue detail lost the live diagram: %+v", detail.Attachments)
	}
	createCommentWithAttachment(t, testHandler, issue, first.ID).Want(http.StatusConflict)
	if dbfx.Count(t, "SELECT count(*) FROM issue_wakeup_receipt WHERE wakeup_id=$1", rule) != 0 ||
		dbfx.Count(t, "SELECT count(*) FROM comment WHERE issue_id=$1", issue) != 0 {
		t.Fatal("diagram created a wakeup or comment")
	}
	snapshot := upload(testUserID, issue, name, "approved", "", http.StatusOK)
	createCommentWithAttachment(t, testHandler, issue, snapshot.ID).Want(http.StatusCreated)
	other := upload(testUserID, issue, "second-state.html", "other", "sop-state", http.StatusOK)
	separate := upload(testUserID, dbfx.Issue(t, "another issue"), name, "new", "sop-state", http.StatusOK)
	last := upload(testUserID, issue, name, "done", "sop-state", http.StatusOK)
	if last.ID != first.ID || last.ArtifactRevision != 3 || snapshot.ArtifactRevision != 0 ||
		content(first.ID) != "<!doctype html>done" || content(snapshot.ID) != "<!doctype html>approved" ||
		content(other.ID) != "<!doctype html>other" || content(separate.ID) != "<!doctype html>new" {
		t.Fatal("artifact crossed an issue, filename or snapshot boundary")
	}
	var inventory []AttachmentResponse
	req := withURLParam(newRequest(http.MethodGet, "/api/issues/"+issue+"/attachments", nil), "id", issue)
	testutil.Call(t, testHandler.ListAttachments, req).Want(http.StatusOK).JSON(&inventory)
	if len(inventory) != 3 || dbfx.Count(t, "SELECT count(*) FROM issue_wakeup_receipt WHERE wakeup_id=$1", rule) == 0 {
		t.Fatalf("inventory or ordinary attachment wakeup changed: %+v", inventory)
	}
	guest := newGuestFixture(t)
	upload(guest.guest, guest.sharedIssue, name, "guest", "sop-state", http.StatusForbidden)
	upload(testUserID, issue, "approval.html", "saved", "sop-state", http.StatusBadRequest)
}
