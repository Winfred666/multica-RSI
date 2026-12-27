import type { RefObject } from "react";
import StarterKit from "@tiptap/starter-kit";
import { CodeBlockExtension } from "./code-block";
import Placeholder from "@tiptap/extension-placeholder";
import Link from "@tiptap/extension-link";
import Typography from "@tiptap/extension-typography";
import TableRow from "@tiptap/extension-table-row";
import TableHeader from "@tiptap/extension-table-header";
import TableCell from "@tiptap/extension-table-cell";
import { Table } from "@tiptap/extension-table";
import { Markdown } from "@tiptap/markdown";
import Collaboration from "@tiptap/extension-collaboration";
import CollaborationCaret from "@tiptap/extension-collaboration-caret";
import { CollaborationSelectionSync } from "./collaboration-selection";
import type * as Y from "yjs";
import type { Awareness } from "y-protocols/awareness";
import { coalesceAwarenessChanges } from "./coalesced-awareness";
import {
  COLLAB_FIELD,
  createMarkedInstance,
  ImageSchema,
  MARKDOWN_OPTIONS,
  STARTER_KIT_OPTIONS,
} from "../schema";
import { ReactNodeViewRenderer } from "@tiptap/react";
import type { AnyExtension } from "@tiptap/core";
import type { UploadResult } from "@multica/core/hooks/use-file-upload";
import type { AgentSkillRef } from "@multica/core/types";
import { shouldAutoLink } from "@multica/ui/markdown/linkify";
import { BaseMentionExtension } from "./mention-extension";
import { createMentionSuggestion, type MentionItem } from "./mention-suggestion";
import {
  createIssueIdentifierAutolinkExtension,
  type IssueIdentifierResolver,
} from "./issue-identifier-autolink";
import { SlashCommandExtension } from "./slash-command-extension";
import { createBuiltinCommandSuggestion } from "./slash-command-suggestion";
import type { BuiltinCommandSuggestionOptions } from "./slash-command-suggestion";
import { createSkillSuggestionExtension, type SkillPickerMode } from "./skill-suggestion";
import { createBlockInsertSuggestion } from "./block-insert-suggestion";
import { SuggestionTriggerArmingExtension } from "./suggestion-trigger-arming";
import { CodeBlockView } from "./code-block-view";
import { TableView } from "./table-view";
import { RICH_TABLE_CHROME_ATTRIBUTE } from "../../rich-content/rich-table";
import { focusTableActions } from "./table-edit-controls";
import { PatchedListItem, PatchedOrderedList, PatchedTaskItem, PatchedTaskList } from "./list-item";
import { createMarkdownPasteExtension } from "./markdown-paste";
import { createMarkdownCopyExtension } from "./markdown-copy";
import { createBlurShortcutExtension } from "./blur-shortcut";
import { createSubmitShortcutExtension } from "./submit-shortcut";
import { createFileUploadExtension } from "./file-upload";
import { FileCardExtension } from "./file-card";
import { ImageView } from "./image-view";
import { BlockMathExtension, InlineMathExtension } from "./math";
import { HighlightExtension } from "./highlight";
import { CalloutExtension } from "./callout";
import {
  ToggleContentExtension,
  ToggleExtension,
  ToggleSummaryExtension,
} from "./toggle";
import { MoveBlockExtension } from "./move-block";
import { TaskPrefixChipExtension } from "./task-prefix-chip";
import { createIssueHashMentionExtension } from "./issue-mention-suggestion";
import { codeLowlight } from "../syntax-highlight";

const LinkExtension = Link.extend({ inclusive: false }).configure({
  openOnClick: false,
  protocols: ["siyuan", "chatcut"],
  autolink: true,
  linkOnPaste: true,
  defaultProtocol: "https",
  shouldAutoLink,
});

export const ImageExtension = ImageSchema.extend({
  addNodeView() {
    return ReactNodeViewRenderer(ImageView, {
      stopEvent: ({ event }) =>
        event.target instanceof Element &&
        event.target.closest(".image-caption-wrap, input, textarea") !== null,
    });
  },
});

export interface EditorCollaboration {
  document: Y.Doc;
  provider: { awareness: Awareness | null; hasUnsyncedChanges?: boolean };
  user: { name: string; color: string; [field: string]: unknown };
}

export interface EditorExtensionsOptions {
  placeholder?: string | (() => string);
  queryClient?: import("@tanstack/react-query").QueryClient;
  onEscapeRef?: RefObject<(() => void) | null> | null;
  onSubmitRef?: RefObject<(() => void) | undefined>;
  onAlternateSubmitRef?: RefObject<(() => void) | undefined>;
  onEnterRef?: RefObject<(() => void) | undefined>;
  onUploadFileRef?: RefObject<
    ((file: File, uploadId: string) => Promise<UploadResult | null>) | undefined
  >;
  pasteAsFileThresholdRef?: RefObject<number | undefined>;
  disableMentions?: boolean;
  mentionMode?: "default" | "context";
  getMentionContextItems?: () => MentionItem[];
  mentionHideGuests?: boolean;
  mentionHideSquads?: boolean;
  enableSlashCommands?: boolean;
  slashCommandMode?: "command" | "blocks";
  disableSkills?: boolean;
  skillPickerMode?: SkillPickerMode;
  getSlashSkills?: () => AgentSkillRef[];
  quickActionMenu?: BuiltinCommandSuggestionOptions;
  resolveIssueIdentifierRef?: RefObject<IssueIdentifierResolver | undefined>;
  collaboration?: EditorCollaboration;
}

export function createEditorExtensions(
  options: EditorExtensionsOptions,
): AnyExtension[] {
  const { placeholder: placeholderText } = options;

  return [
    StarterKit.configure({
      ...STARTER_KIT_OPTIONS,
      ...(options.collaboration ? { undoRedo: false } : {}),
    }),
    PatchedListItem,
    PatchedOrderedList,
    PatchedTaskList,
    PatchedTaskItem,
    CodeBlockExtension.extend({
      addNodeView() {
        return ReactNodeViewRenderer(CodeBlockView);
      },
    }).configure({ lowlight: codeLowlight }),
    LinkExtension,
    ImageExtension,
    Table.extend({
      addKeyboardShortcuts() {
        return {
          ...this.parent?.(),
          "Alt-F10": () => focusTableActions(this.editor),
        };
      },
      addNodeView() {
        return ReactNodeViewRenderer(TableView, {
          contentDOMElementTag: "tbody",
          stopEvent: ({ event }) =>
            event.target instanceof Element &&
            event.target.closest(`[${RICH_TABLE_CHROME_ATTRIBUTE}]`) !== null,
        });
      },
    }).configure({ resizable: false, renderWrapper: true }),
    TableRow,
    TableHeader,
    TableCell,
    BlockMathExtension,
    InlineMathExtension,
    HighlightExtension,
    CalloutExtension,
    ToggleExtension,
    ToggleSummaryExtension,
    ToggleContentExtension,
    MoveBlockExtension,
    TaskPrefixChipExtension,
    Markdown.configure({ ...MARKDOWN_OPTIONS, marked: createMarkedInstance() }),
    createMarkdownCopyExtension(),
    FileCardExtension,
    SuggestionTriggerArmingExtension,
    BaseMentionExtension.configure({
      HTMLAttributes: { class: "mention" },
      ...(options.disableMentions
        ? { suggestion: { allow: () => false } }
        : options.queryClient
          ? { suggestion: createMentionSuggestion(options.queryClient, { mode: options.mentionMode, getContextItems: options.getMentionContextItems, hideGuests: options.mentionHideGuests, hideSquads: options.mentionHideSquads }) }
          : {}),
    }),
    ...(!options.disableMentions && options.queryClient
      ? [createIssueHashMentionExtension(options.queryClient)]
      : []),
    ...(!options.disableMentions && options.resolveIssueIdentifierRef
      ? [
          createIssueIdentifierAutolinkExtension({
            resolveRef: options.resolveIssueIdentifierRef,
          }),
        ]
      : []),
    SlashCommandExtension.configure({
      HTMLAttributes: { class: "slash-command" },
      suggestion: !options.enableSlashCommands
        ? { char: "/", allow: () => false }
        : options.slashCommandMode === "blocks"
          ? createBlockInsertSuggestion(options.onUploadFileRef)
          : options.slashCommandMode === "command"
            ? createBuiltinCommandSuggestion(options.quickActionMenu)
            : { char: "/", allow: () => false },
    }),
    ...(!options.disableMentions && !options.disableSkills && (options.queryClient || options.getSlashSkills || options.quickActionMenu?.getSkills)
      ? [
          createSkillSuggestionExtension({
            queryClient: options.queryClient,
            mode: options.skillPickerMode ?? "reference",
            getTargetSkills: (editor) => {
              const direct = options.getSlashSkills?.() ?? [];
              if (direct.length > 0) return direct;
              return options.quickActionMenu?.getSkills?.(editor) ?? [];
            },
            subscribeTargetSkills: options.quickActionMenu?.subscribeQuickActions,
          }),
        ]
      : []),
    Typography,
    Placeholder.configure({ placeholder: placeholderText }),
    createMarkdownPasteExtension(),
    createSubmitShortcutExtension(
      () => {
        const fn = options.onSubmitRef?.current;
        if (!fn) return false;
        fn();
        return true;
      },
      () => options.onEnterRef?.current,
      () => {
        const fn = options.onAlternateSubmitRef?.current;
        if (!fn) return false;
        fn();
        return true;
      },
    ),
    createBlurShortcutExtension(options.onEscapeRef),
    createFileUploadExtension(options.onUploadFileRef!, options.pasteAsFileThresholdRef),
    ...(options.collaboration
      ? [
          Collaboration.configure({
            document: options.collaboration.document,
            field: COLLAB_FIELD,
          }),
          CollaborationSelectionSync.configure({ document: options.collaboration.document }),
          CollaborationCaret.configure({
            provider: {
              awareness:
                options.collaboration.provider.awareness &&
                coalesceAwarenessChanges(options.collaboration.provider.awareness),
            },
            user: options.collaboration.user,
            render: renderCaret,
          }),
        ]
      : []),
  ];
}

function renderCaret(user: Record<string, string>): HTMLElement {
  const caret = document.createElement("span");
  caret.classList.add("collaboration-carets__caret");
  caret.setAttribute("aria-hidden", "true");
  if (user.id) caret.dataset.collaborator = `${user.kind ?? "member"}:${user.id}`;
  caret.style.borderColor = user.color ?? "";
  const label = document.createElement("div");
  label.classList.add("collaboration-carets__label");
  label.style.backgroundColor = user.color ?? "";
  label.textContent = user.name ?? "";
  caret.append(label);
  return caret;
}
