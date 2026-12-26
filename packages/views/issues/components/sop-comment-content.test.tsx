import { fireEvent, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import type { TimelineEntry } from "@multica/core/types";
import { renderWithI18n } from "../../test/i18n";
import { SOPCommentContent, SOPRawToggle } from "./sop-comment-content";

const { preview, createComment, subscribe, reconnect, getAttachment, getAttachmentTextContent } = vi.hoisted(() => ({
  preview: vi.fn(), createComment: vi.fn(), subscribe: vi.fn(), reconnect: vi.fn(),
  getAttachment: vi.fn(), getAttachmentTextContent: vi.fn(),
}));
vi.mock("@multica/core/api", () => ({ api: { getCommentSubIssuePreview: preview, createComment,
  getAttachment, getAttachmentTextContent, getBaseUrl: () => "" } }));
vi.mock("@multica/core/hooks", () => ({ useWorkspaceId: () => "workspace" }));
vi.mock("@multica/core/realtime", () => ({ useWSEvent: subscribe, useWSReconnect: reconnect }));
vi.mock("../../navigation", () => ({ useNavigation: () => ({}) }));
vi.mock("../../editor", async () => ({
  ...await import("../../editor/attachment"),
  ...await import("../../editor/preview-sequence-context"),
  ReadonlyContent: ({ content }: { content: string }) => <div>{content}</div>,
}));

const questionId = "11111111-1111-4111-8111-111111111111";
const href = `/acme/issues/source#comment-${questionId}`;
const prose = `For the owner.\n\n[Question](${href})`;
const output = { status: "review", instruction: "Approve this change?", next_step: [
  { instruction: "Approve", command: "multica sop run review approve" },
] };
const render = (answered = false) => `!sop-render review {}\n${JSON.stringify({ ...output, ...(answered ? { args: ["approve"] } : {}) })}`;
const entry = (content: string): TimelineEntry => ({
  id: "forward", type: "comment", actor_type: "agent", actor_id: "agent", created_at: "2026-11-14T10:00:00Z", content,
});
const sourceComment = (id: string, content: string) => ({
  id, content, parent_id: null, type: "comment", author: { type: "agent", id: "agent", name: "Renderer" },
  created_at: "2026-11-14T10:00:00Z", updated_at: "2026-11-14T10:00:00Z", revision: 1, attachments: [],
});
function mount(content: string, raw = false, client = new QueryClient({
  defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
})) {
  return renderWithI18n(<QueryClientProvider client={client}>
    <SOPRawToggle entry={entry(content)} pressed={raw} onClick={() => {}} />
    <SOPCommentContent issueId="recipient" entry={entry(content)} currentUserId="member" raw={raw} />
  </QueryClientProvider>);
}
beforeEach(() => {
  vi.clearAllMocks();
  preview.mockResolvedValue({ source_issue: { id: "source", title: "Source title" }, anchor_comment_id: questionId,
    comment_thread: [sourceComment("earlier", "Prior source-thread context"), sourceComment(questionId, render())] });
  createComment.mockResolvedValue({ id: "answer", trigger_outcomes: [{ status: "queued" }] });
});

it("renders pending source-thread context and submits using the source question, not the forward", async () => {
  const { container } = mount(prose);
  expect(await screen.findByText("Prior source-thread context")).toBeVisible();
  expect(screen.getByRole("link", { name: "Source title" })).toHaveAttribute("href", href);
  expect(preview).toHaveBeenCalledWith(questionId);
  expect(container.querySelector("[data-sop-source-window]")).toHaveClass("overflow-y-auto", "overscroll-contain");
  fireEvent.click(screen.getByRole("radio", { name: "Approve" }));
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  await waitFor(() => expect(createComment).toHaveBeenCalledWith("source",
    `!sop-remote review {"args":["approve"],"que_comment_id":"${questionId}"}`,
    undefined, questionId, undefined, undefined, undefined, expect.any(String)));
});

it("mirrors source updates and uses the same questionnaire renderer for delivered answers", async () => {
  const mirror = mount(prose);
  await screen.findByText("Prior source-thread context");
  preview.mockResolvedValue({ source_issue: { id: "source", title: "Source title" }, anchor_comment_id: questionId,
    comment_thread: [sourceComment("earlier", "Prior source-thread context"), sourceComment(questionId, render(true))] });
  const updated = subscribe.mock.calls.findLast(([event]) => event === "comment:updated")![1];
  updated({ comment: { issue_id: "source" } });
  expect(await screen.findByText("Answered")).toBeVisible();
  expect(screen.getByRole("radio", { name: "Approve" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "Approve" })).toBeDisabled();
  expect(mirror.container.querySelector("[data-sop-source-window]")).not.toBeNull();
  mirror.unmount();
  mount(render(true));
  expect(screen.getByText("Answered")).toBeVisible();
  expect(screen.getByRole("radio", { name: "Approve" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "Approve" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Submit" })).toBeNull();
});

it.each(["source", "MAIN"])("refreshes the open review.html card in %s on replacement", async (location) => {
  const id = "22222222-2222-4222-8222-222222222222";
  const content = `!sop-render review {}\n${JSON.stringify({ ...output, status: "manual_approve", attachment_id: id })}`;
  preview.mockResolvedValue({ source_issue: { id: "source", title: "Source title" },
    comment_thread: [sourceComment(questionId, content)] });
  let revision = 1;
  getAttachment.mockImplementation(async () => ({ id, filename: "review.html", content_type: "text/html",
    artifact_revision: revision, size_bytes: 30, workspace_id: "workspace",
    url: "/file", markdown_url: "/file", download_url: `/api/attachments/${id}/download` }));
  getAttachmentTextContent.mockImplementation(async () => ({
    text: `<p>review-${revision}</p>`, originalContentType: "text/html",
  }));
  const client = new QueryClient();
  mount(location === "MAIN" ? prose : content, false, client);
  fireEvent.click(await screen.findByRole("button", { name: "review.html" }));
  const body = () => document.querySelector("iframe")?.getAttribute("srcdoc");
  await waitFor(() => expect(body()).toContain("review-1"));
  revision++;
  await client.invalidateQueries({ queryKey: ["attachment-preview-page", id] });
  await waitFor(() => expect(body()).toContain("review-2"));
  expect(body()).not.toContain("review-1");
  expect(getAttachment).toHaveBeenLastCalledWith(id);
});

it("keeps the pending forward available as raw content without loading its mirror", () => {
  const { container } = mount(prose, true);
  expect(container.querySelector("pre")?.textContent).toBe(prose);
  expect(screen.getByRole("button", { name: "View source" })).toHaveAttribute("aria-pressed", "true");
  expect(preview).not.toHaveBeenCalled();
  expect(subscribe).not.toHaveBeenCalled();
});

it("keeps the decision editable when a stored reply did not queue a command", async () => {
  createComment.mockResolvedValueOnce({ id: "answer", trigger_outcomes: [{ status: "blocked" }] });
  mount(render());
  fireEvent.click(screen.getByRole("radio", { name: "Approve" }));
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be queued");
  expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled();
  expect(screen.queryByText("Answered")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Submitted");
  expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled();
});
