/**
 * Issue deliverables — the files an issue as a whole has produced (MUL-7649).
 *
 * Comments and explicitly published issue artifacts supply deliverables.
 * Ordinary description attachments are inputs and never count.
 *
 * Re-uploading a file under the same name and type is a new VERSION of that
 * file, not another deliverable: agents iterate on a report or a screenshot
 * across runs, and the reader wants the latest one with its history behind
 * it, not five near-identical rows.
 *
 * The complete attachment inventory supplies older origins; loaded timeline
 * comments overlay it so new uploads and tombstones remain current.
 *
 * Pure — no React, no DOM, no platform APIs.
 */

import type { TimelineEntry } from "../types";
import type { Attachment } from "../types/attachment";

type DeliverableSource = TimelineEntry | (Omit<TimelineEntry, "type"> & { type: "artifact" });

/** The fields used to collect files from a deliverable source. */
export interface DeliverableSourceComment {
  id: string;
  type?: string;
  attachments?: ReadonlyArray<Attachment> | null;
  /** Tombstoned comments render no files, so they contribute none. */
  deleted_at?: string | null;
}

export interface DeliverableFile {
  /** Identity shared by every version: normalized content type + filename. */
  key: string;
  /** Immutable uploads in time order, followed by the live artifact if present. */
  versions: Attachment[];
  /** The current file to display and open. */
  latest: Attachment;
}

function normalizeContentType(contentType: string): string {
  const ct = (contentType ?? "").toLowerCase().trim();
  const semi = ct.indexOf(";");
  return (semi >= 0 ? ct.slice(0, semi) : ct).trim();
}

/**
 * Two uploads are versions of one file when their name and type match. The
 * type is compared without parameters so `text/html; charset=utf-8` from one
 * client and `text/html` from another still line up.
 */
export function deliverableKey(
  attachment: Pick<Attachment, "filename" | "content_type">,
): string {
  return `${normalizeContentType(attachment.content_type)}\u0000${(attachment.filename ?? "").trim()}`;
}

// Oldest first. Attachment ids are UUIDv7, so the id breaks a created_at tie
// in upload order.
function compareUploadOrder(a: Attachment, b: Attachment): number {
  const at = Date.parse(a.created_at);
  const bt = Date.parse(b.created_at);
  if (at !== bt) return (Number.isNaN(at) ? 0 : at) - (Number.isNaN(bt) ? 0 : bt);
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

/**
 * Group every file uploaded in `comments` into deliverables, newest first
 * (by each file's latest version).
 */
export function collectDeliverableFiles(
  comments: ReadonlyArray<DeliverableSourceComment | null | undefined>,
): DeliverableFile[] {
  const byKey = new Map<string, Attachment[]>();
  const seen = new Set<string>();

  for (const comment of comments) {
    if (!comment || comment.deleted_at) continue;
    if (comment.type !== undefined && comment.type !== "comment" && comment.type !== "artifact") continue;
    for (const attachment of comment.attachments ?? []) {
      if (!attachment?.id || seen.has(attachment.id)) continue;
      seen.add(attachment.id);
      const key = deliverableKey(attachment);
      const versions = byKey.get(key);
      if (versions) versions.push(attachment);
      else byKey.set(key, [attachment]);
    }
  }

  const files: DeliverableFile[] = [];
  for (const [key, versions] of byKey) {
    // A same-named snapshot cannot take over a live artifact's link.
    versions.sort((a, b) => {
      if (a.artifact_revision && !b.artifact_revision) return 1;
      if (b.artifact_revision && !a.artifact_revision) return -1;
      return compareUploadOrder(a, b);
    });
    files.push({ key, versions, latest: versions[versions.length - 1]! });
  }
  return files.sort((a, b) => compareUploadOrder(b.latest, a.latest));
}

/**
 * The deliverable a "latest version" link names: the file called `filename`,
 * compared after trimming like `deliverableKey` does. A name uploaded under
 * two content types can have two deliverables. A live artifact owns its
 * link, otherwise take the newest upload.
 */
export function findDeliverableByName(
  files: ReadonlyArray<DeliverableFile>,
  filename: string,
): DeliverableFile | undefined {
  const name = (filename ?? "").trim();
  if (!name) return undefined;
  const matches = files.filter((file) => (file.latest.filename ?? "").trim() === name);
  return matches.find((file) => file.latest.artifact_revision) ?? matches[0];
}

/**
 * The deliverable an attachment belongs to and its 1-based version number, or
 * undefined when the attachment is not a deliverable (a description file, a
 * file from another surface).
 */
export function findDeliverableVersion(
  files: ReadonlyArray<DeliverableFile>,
  attachmentId: string,
): { file: DeliverableFile; version: number } | undefined {
  if (!attachmentId) return undefined;
  for (const file of files) {
    const index = file.versions.findIndex((v) => v.id === attachmentId);
    if (index >= 0) return { file, version: index + 1 };
  }
  return undefined;
}

/** Issue artifacts have no comment to locate. Other files need a live origin. */
export function deliverableInventoryFromAttachments(
  attachments: readonly Attachment[],
): DeliverableSource[] {
  const sources = new Map<string, DeliverableSource & { attachments: Attachment[] }>();
  for (const file of attachments) {
    if (file.artifact_revision && file.issue_id && !file.comment_id) {
      sources.set(file.id, {
        type: "artifact", id: file.id, actor_type: file.uploader_type,
        actor_id: file.uploader_id, created_at: file.created_at, attachments: [file],
      });
      continue;
    }
    const { comment_id: id, comment_author_type: actorType, comment_author_id: actorId, comment_created_at: createdAt } = file;
    if (!id || !actorType || !actorId || !createdAt) continue;
    const comment = sources.get(id);
    if (comment) comment.attachments.push(file);
    else sources.set(id, {
      type: "comment", id, actor_type: actorType, actor_id: actorId, created_at: createdAt, attachments: [file],
    });
  }
  return [...sources.values()];
}

/** Live comments override inventory metadata, including tombstones. */
export function mergeDeliverableSources(
  inventory: readonly DeliverableSource[],
  timeline: readonly TimelineEntry[],
): DeliverableSource[] {
  const comments = new Map(inventory.map((entry) => [entry.id, entry]));
  for (const entry of timeline) {
    if (entry.type === "comment") comments.set(entry.id, entry);
  }
  return [...comments.values()].filter((entry) => !entry.deleted_at)
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
}
