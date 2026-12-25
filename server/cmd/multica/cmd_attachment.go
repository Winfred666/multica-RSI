package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/spf13/cobra"

	"github.com/multica-ai/multica/server/internal/cli"
)

var attachmentCmd = &cobra.Command{
	Use:   "attachment",
	Short: "Work with attachments",
}

var attachmentDownloadCmd = &cobra.Command{
	Use:   "download <attachment-id>",
	Short: "Download an attachment to a local file",
	Long:  "Download an attachment by its ID to a local file.",
	Example: `  # Download an image attachment to the current directory
  $ multica attachment download abc123

  # Download to a directory inside the working directory (keep agent
  # downloads out of /tmp and other machine-shared paths, MUL-4252)
  $ multica attachment download abc123 -o ./attachments`,
	Args: exactArgs(1),
	RunE: runAttachmentDownload,
}

var attachmentUploadCmd = &cobra.Command{
	Use:   "upload <path>",
	Short: "Upload a file to an issue or chat reply",
	Long: `With --issue, upload a local file directly to the issue. Add --replace on
every upload to keep one deliverable per issue and filename. Edit the file
locally and repeat the command. Its id and markdown_url stay the same.
Without --replace each issue upload creates a separate snapshot.

With no --issue, attach the file to the current chat reply. The task defaults
to MULTICA_TASK_ID. Use the returned markdown snippet to place the file
inline in the reply.`,
	Example: `  $ multica attachment upload review.html --issue MUL-123 --replace
  $ multica attachment upload ./chart.png`,
	Args: exactArgs(1),
	RunE: runAttachmentUpload,
}

func init() {
	attachmentCmd.AddCommand(attachmentDownloadCmd)
	attachmentCmd.AddCommand(attachmentUploadCmd)

	attachmentDownloadCmd.Flags().StringP("output-dir", "o", ".", "Directory to save the downloaded file")
	registerAttachmentUploadFlags(attachmentUploadCmd)
}

func registerAttachmentUploadFlags(cmd *cobra.Command) {
	cmd.Flags().String("task", "", "Chat task id to attach to (defaults to MULTICA_TASK_ID)")
	cmd.Flags().String("issue", "", "Issue key or UUID to attach to")
	cmd.Flags().Bool("replace", false, "Create or replace the issue deliverable with this filename")
	cmd.Flags().String("artifact-key", "", "Skip replacement if this key matches the current revision (up to 64 bytes)")
	cmd.Flags().Bool("allow-external-file", false, "Allow issue uploads from outside the current working directory")
	cmd.Flags().String("output", "json", "Output format (json)")
	cmd.MarkFlagsMutuallyExclusive("issue", "task")
}

func runAttachmentUpload(cmd *cobra.Command, args []string) error {
	client, err := newAPIClient(cmd)
	if err != nil {
		return err
	}

	if output, _ := cmd.Flags().GetString("output"); output != "json" {
		return fmt.Errorf("attachment upload supports only --output json")
	}
	path := args[0]
	if isHTTPURL(path) {
		return fmt.Errorf("upload accepts a local file path, not a URL: %s", path)
	}
	toIssue := cmd.Flags().Changed("issue")
	taskID, _ := cmd.Flags().GetString("task")
	replace, _ := cmd.Flags().GetBool("replace")
	key, _ := cmd.Flags().GetString("artifact-key")
	if key != "" && !replace {
		return fmt.Errorf("--artifact-key requires --replace")
	}
	if toIssue {
		if err := ensureAttachmentWithinWorkdir(cmd, path); err != nil {
			return err
		}
	} else {
		if replace {
			return fmt.Errorf("--replace requires --issue")
		}
		if taskID == "" {
			taskID = client.TaskID
		}
		if taskID == "" {
			return fmt.Errorf("no chat task in context: pass --issue <id> or specify a chat task via --task or MULTICA_TASK_ID")
		}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("read file %s: %w", path, err)
	}

	ctx, cancel := context.WithTimeout(context.Background(), cli.AtLeastAPITimeout(60*time.Second))
	defer cancel()

	var att cli.AttachmentResponse
	if toIssue {
		issue, _ := cmd.Flags().GetString("issue")
		ref, resolveErr := resolveIssueRef(ctx, client, issue)
		if resolveErr != nil {
			return resolveErr
		}
		if replace {
			att, err = client.ReplaceIssueAttachment(ctx, data, path, ref.ID, key)
		} else {
			att, err = client.UploadIssueAttachment(ctx, data, path, ref.ID)
		}
	} else {
		att, err = client.UploadChatAttachment(ctx, data, path, taskID)
	}
	if err != nil {
		return fmt.Errorf("upload attachment: %w", err)
	}

	filename := filepath.Base(path)
	markdown := attachmentMarkdown(filename, att.ContentType, att.MarkdownURL)
	fmt.Fprintln(os.Stderr, "Uploaded:", filename)
	if toIssue {
		return cli.PrintJSON(os.Stdout, struct {
			cli.AttachmentResponse
			Markdown string `json:"markdown"`
		}{att, markdown})
	}

	return cli.PrintJSON(os.Stdout, map[string]any{
		"id":           att.ID,
		"filename":     filename,
		"markdown_url": att.MarkdownURL,
		"markdown":     markdown,
	})
}

// attachmentMarkdown renders the markdown snippet that makes an uploaded file
// visible in a body: images inline via `![...]( )`, every other file as a
// block-level attachment card via `!file[...]( )`. The label is escaped so a
// name like `report[v2].pdf` stays one label instead of truncating the
// snippet. Shared by `attachment upload` (prints it for the agent to paste)
// and `issue create --attachment` (appends it to the description).
func attachmentMarkdown(filename, contentType, markdownURL string) string {
	label := escapeMarkdownLabel(filename)
	if strings.HasPrefix(contentType, "image/") {
		return fmt.Sprintf("![%s](%s)", label, markdownURL)
	}
	return fmt.Sprintf("!file[%s](%s)", label, markdownURL)
}

// escapeMarkdownLabel escapes the metacharacters a markdown link/image label
// may not contain unescaped ([ ] ( ) and backslash), so a filename like
// `report[v2].pdf` stays a single valid label instead of truncating the
// snippet. Kept in sync with the renderers' unescape set
// (packages/ui/markdown/file-cards.ts).
func escapeMarkdownLabel(s string) string {
	return strings.NewReplacer(
		`\`, `\\`,
		`[`, `\[`,
		`]`, `\]`,
		`(`, `\(`,
		`)`, `\)`,
	).Replace(s)
}

func runAttachmentDownload(cmd *cobra.Command, args []string) error {
	client, err := newAPIClient(cmd)
	if err != nil {
		return err
	}

	ctx, cancel := context.WithTimeout(context.Background(), cli.AtLeastAPITimeout(60*time.Second))
	defer cancel()

	// Fetch attachment metadata (includes signed download_url).
	var att struct {
		ID          string      `json:"id"`
		Filename    string      `json:"filename"`
		DownloadURL string      `json:"download_url"`
		Size        json.Number `json:"size_bytes"`
	}
	if err := client.GetJSON(ctx, "/api/attachments/"+args[0], &att); err != nil {
		return fmt.Errorf("get attachment: %w", err)
	}

	if att.DownloadURL == "" {
		return fmt.Errorf("attachment has no download URL")
	}

	filename := filepath.Base(att.Filename)
	if filename == "" || filename == "." {
		filename = args[0]
	}

	// Download the file content.
	data, err := client.DownloadFile(ctx, att.DownloadURL)
	if err != nil {
		return fmt.Errorf("download file: %w", err)
	}

	if att.Size != "" {
		expected, err := att.Size.Int64()
		if err != nil {
			return fmt.Errorf("invalid attachment size: %w", err)
		}
		if int64(len(data)) != expected {
			return fmt.Errorf("download file: expected %d bytes, received %d", expected, len(data))
		}
	}

	// Write to the output directory, creating it if needed so `-o` works
	// against a directory that does not exist yet (the help example's
	// `-o ./attachments` in a clean workdir).
	outputDir, _ := cmd.Flags().GetString("output-dir")
	if outputDir != "" {
		if err := os.MkdirAll(outputDir, 0o755); err != nil {
			return fmt.Errorf("create output directory: %w", err)
		}
	}
	destPath := filepath.Join(outputDir, filename)

	if err := os.WriteFile(destPath, data, 0o644); err != nil {
		return fmt.Errorf("write file: %w", err)
	}

	// Print the absolute path so agents can reference the file.
	abs, err := filepath.Abs(destPath)
	if err != nil {
		abs = destPath
	}
	fmt.Fprintln(os.Stderr, "Downloaded:", abs)

	// Also print as JSON for --output json compatibility.
	return cli.PrintJSON(os.Stdout, map[string]any{
		"id":       att.ID,
		"filename": filename,
		"path":     abs,
		"size":     att.Size.String(),
	})
}
