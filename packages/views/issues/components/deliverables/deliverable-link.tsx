"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  findDeliverableByName,
  type DeliverableFile,
} from "@multica/core/attachments/deliverables";
import { issueAttachmentsOptions, issueTimelineOptions } from "@multica/core/issues/queries";
import { defaultQueryRetry } from "@multica/core/query-client";
import { useWorkspacePaths, type IssueRouteRef } from "@multica/core/paths";
import { copyText } from "@multica/ui/lib/clipboard";
import { useNavigation } from "../../../navigation";
import { useT } from "../../../i18n";
import { usePreviewSequence } from "../../../editor";
import { useOpenAttachment } from "./use-open-attachment";

/**
 * Copy the "latest version" link of a deliverable: the issue's
 * `/deliverables/<name>` route, which always opens the newest upload of the
 * file. Never a link to one upload, so a link shared once keeps showing the
 * file as it is revised.
 *
 * `issueRef` is the issue identifier (`MUL-123`) or, before it is known, the
 * UUID. Returns undefined without one, so callers render no button.
 */
export function useCopyDeliverableLink(
  issueRef: IssueRouteRef | undefined,
): ((filename: string) => void) | undefined {
  const { t } = useT("issues");
  const paths = useWorkspacePaths();
  const navigation = useNavigation();
  // `paths` and the navigation adapter are rebuilt every render; read them at
  // click time so the callback stays stable for memoized rows.
  const latest = useRef({ paths, navigation });
  latest.current = { paths, navigation };
  const copy = useCallback(
    (filename: string) => {
      if (!issueRef) return;
      const { paths, navigation } = latest.current;
      const url = navigation.getShareableUrl(paths.issueDeliverable(issueRef, filename));
      void copyText(url).then((ok) => {
        if (ok) toast.success(t(($) => $.detail.link_copied));
        else toast.error(t(($) => $.detail.link_copy_failed));
      });
    },
    [issueRef, t],
  );
  return issueRef ? copy : undefined;
}

export type DeliverableReadStatus = "pending" | "ready" | "failed";

/**
 * A link can name a comment upload or an issue artifact. Both queries may
 * have indefinitely fresh cached data. Wait for the page to render both
 * server answers before opening a file or reporting it missing.
 */
export function useFreshDeliverableRead(
  issueId: string,
  name: string | undefined,
  timelineUpdatedAt: number,
  attachmentsUpdatedAt: number,
): DeliverableReadStatus {
  const qc = useQueryClient();
  const [read, setRead] = useState<{
    key: string;
    timelineAt: number;
    attachmentsAt: number;
    failed?: boolean;
  } | null>(null);
  const key = name === undefined ? null : `${issueId}\u0000${name}`;

  useEffect(() => {
    if (key === null) return;
    let cancelled = false;
    setRead(null);
    const timeline = issueTimelineOptions(issueId);
    const attachments = issueAttachmentsOptions(issueId);
    Promise.all([
      qc.fetchQuery({ ...timeline, staleTime: 0, retry: defaultQueryRetry }),
      qc.fetchQuery({ ...attachments, staleTime: 0, retry: defaultQueryRetry }),
    ]).then(
      () => {
        if (cancelled) return;
        setRead({
          key,
          timelineAt: qc.getQueryState(timeline.queryKey)?.dataUpdatedAt ?? 0,
          attachmentsAt: qc.getQueryState(attachments.queryKey)?.dataUpdatedAt ?? 0,
        });
      },
      () => {
        if (!cancelled) setRead({ key, failed: true, timelineAt: 0, attachmentsAt: 0 });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [qc, issueId, key]);

  if (!read || read.key !== key) return "pending";
  if (read.failed) return "failed";
  return timelineUpdatedAt >= read.timelineAt && attachmentsUpdatedAt >= read.attachmentsAt ? "ready" : "pending";
}

/**
 * Tracks the reader through the file a `/deliverables/<name>` link opened, and
 * calls `onDone` (which gives the address back) once they are done with it.
 *
 * Done is not the viewer closing, nor the overview closing: the reader can go
 * from the viewer to the overview (All deliverables, `G`) and from there back
 * into the viewer. Giving the address back during such a handoff would, on
 * web, swap the deliverable route's page for the issue route's and unmount
 * the surface just opened. So the session follows the reader across both and
 * ends only when neither is left open.
 *
 * Wire `onViewerOpened` / `onViewerClosed` to the `PreviewSequenceProvider`,
 * and the overview callbacks to the host's overview state.
 */
export function useDeliverableLinkSession(onDone: (() => void) | undefined) {
  const sessionRef = useRef<"off" | "viewer" | "overview">("off");
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  const finish = useCallback(() => {
    if (sessionRef.current === "off") return;
    sessionRef.current = "off";
    onDoneRef.current?.();
  }, []);

  return {
    /** The link opened its file in the viewer. */
    onOpenedInViewer: useCallback(() => {
      sessionRef.current = "viewer";
    }, []),
    /** The viewer opened; from the overview, the session moves back into it. */
    onViewerOpened: useCallback(() => {
      if (sessionRef.current === "overview") sessionRef.current = "viewer";
    }, []),
    /** The viewer finished closing; handed to the overview, it goes on there. */
    onViewerClosed: useCallback(() => {
      if (sessionRef.current === "viewer") finish();
    }, [finish]),
    /** The viewer handed over to the overview. Runs before the viewer closes. */
    onOverviewOpenedFromViewer: useCallback(() => {
      if (sessionRef.current === "viewer") sessionRef.current = "overview";
    }, []),
    /**
     * The overview closed. It closes first and then, in the same handler, may
     * open a file in the viewer (`G`, a card), so decide once that handler
     * has run: if the viewer took over, the session goes on there.
     */
    onOverviewClosed: useCallback(() => {
      if (sessionRef.current !== "overview") return;
      queueMicrotask(() => {
        if (sessionRef.current === "overview") finish();
      });
    }, [finish]),
  };
}

/**
 * Opens the deliverable a `/deliverables/<name>` link names, once
 * `useFreshDeliverableRead` reports current files. Mount inside the issue's
 * `PreviewSequenceProvider`, so the file opens in the page's viewer with its
 * versions and info panel.
 *
 * `onDone` fires when the link has been dealt with and the address should go
 * back to the plain issue page: at once when the file is missing or opened
 * outside the page's viewer (downloaded, or the standalone preview), and left
 * to the host when it opened in the viewer, which knows when that closes.
 *
 * Runs once per name: the reader closing the viewer, or a new version
 * arriving, must not re-open it.
 */
export function OpenDeliverableOnLoad({
  name,
  files,
  read,
  onOpenedInViewer,
  onDone,
}: {
  name: string;
  files: ReadonlyArray<DeliverableFile>;
  /**
   * From `useFreshDeliverableRead`. Only `ready` lets a missing file count as
   * missing; on `failed` the link stays in the address, so reloading retries.
   */
  read: DeliverableReadStatus;
  onOpenedInViewer: () => void;
  onDone: () => void;
}) {
  const { t } = useT("issues");
  const { openAt } = usePreviewSequence();
  const { open, modal } = useOpenAttachment();
  const handledRef = useRef<string | null>(null);

  useEffect(() => {
    if (read === "pending" || handledRef.current === name) return;
    handledRef.current = name;
    if (read === "failed") {
      toast.error(t(($) => $.deliverables.link_load_failed, { name }));
      return;
    }
    const file = findDeliverableByName(files, name);
    if (!file) {
      toast.error(t(($) => $.deliverables.not_found, { name }));
      onDone();
      return;
    }
    // The link names this file: if it fails to load, stay on it and say so
    // rather than showing the reader a different one.
    if (openAt(file.latest.id, { stayOnError: true })) {
      onOpenedInViewer();
      return;
    }
    open(file.latest);
    onDone();
  }, [read, name, files, openAt, open, onOpenedInViewer, onDone, t]);

  return modal;
}
