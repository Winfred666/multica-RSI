import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { docKeys } from "@multica/core/docs";
import { WorkspaceSlugProvider } from "@multica/core/paths";
import { workspaceKeys } from "@multica/core/workspace/queries";
import { NavigationProvider } from "../../navigation";
import { renderWithI18n } from "../../test/i18n";
import { signInForTest, signOutForTest } from "../../test/session";
import { liveEditingOff } from "./doc-live-session";
import { DocPage } from "./doc-page";

vi.mock("@multica/core/realtime", () => ({ useWS: () => ({ collabUrl: "ws://collab.test" }) }));

afterEach(() => {
  liveEditingOff.delete("ws://collab.test");
  signOutForTest();
  vi.restoreAllMocks();
});

it("hands each link in the loaded Doc editor to the browser once, with its original URL", async () => {
  const links = Object.entries({
    siyuan: "blocks/example-block",
    chatcut: "open/clip?id=abc%2F123&time=42#notes",
    https: "example.com/notes",
  }).map(([scheme, target]) => ({ label: scheme, url: `${scheme}://${target}` }));
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  signInForTest();
  liveEditingOff.add("ws://collab.test");
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false } } });
  client.setQueryData(workspaceKeys.list(), [{ id: "workspace-1", slug: "acme" }]);
  client.setQueryData(docKeys.detail("workspace-1", "notes"), {
    id: "notes",
    workspaceId: "workspace-1",
    title: "Notes",
    revision: 1,
    updatedAt: "2026-01-01T00:00:00Z",
    content: [
      ...links.map(({ label, url }) => `[${label}](${url})`),
      "[@Ada](mention://member/ada)",
      "[Unsafe](javascript:alert(1))",
    ].join(" "),
  });
  renderWithI18n(
    <QueryClientProvider client={client}>
      <WorkspaceSlugProvider slug="acme">
        <NavigationProvider
          value={{
            pathname: "/acme/docs/notes",
            searchParams: new URLSearchParams(),
            hash: "",
            push: vi.fn(),
            replace: vi.fn(),
            back: vi.fn(),
            getShareableUrl: (path) => path,
          }}
        >
          <DocPage docId="notes" />
        </NavigationProvider>
      </WorkspaceSlugProvider>
    </QueryClientProvider>,
  );

  const selector = '[data-doc-mode="solo"] .ProseMirror a';
  for (const { label, url } of links) {
    const anchor = await screen.findByText(label, { selector });
    expect(anchor).toHaveAttribute("href", url);
    expect(fireEvent.click(anchor)).toBe(false);
    expect(open).toHaveBeenCalledExactlyOnceWith(url, "_blank", "noopener,noreferrer");
    open.mockClear();
  }
  expect(screen.getByText("@Ada")).toHaveClass("mention");
  expect(screen.getByText("Unsafe", { selector })).toHaveAttribute("href", "");
});
