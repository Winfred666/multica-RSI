import { chromium, expect } from "@playwright/test";
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { cpSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const api = process.env.LOCAL_UPLOAD_BASE_URL;
const web = process.env.MULTICA_APP_URL;
const skill = "multica-featssship-develop-review";
const profile = "rsi-" + process.pid;
const email = `${profile}@example.com`;
const read = path => readFileSync(path, "utf8");
const save = (path, value) => writeFileSync(path, JSON.stringify(value));
const run = (cmd, ...args) => execFileSync(cmd, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
const cli = (...args) => JSON.parse(run("multica", ...args, "--output", "json"));
const issue = id => cli("issue", "get", id);
const comments = id => cli("issue", "comment", "list", id);
const runs = id => cli("issue", "runs", id);
const comment = (id, text, parent) =>
  cli("issue", "comment", "add", id, "--content", text, ...(parent ? ["--parent", parent] : []));
const create = (title, agent) => cli("issue", "create", "--no-start", "--title", title,
  "--status", agent ? "todo" : "backlog", ...(agent ? ["--assignee-id", agent] : []));
const wait = fn => expect.poll(fn, { timeout: 45000 }).toBeTruthy();
const state = (id, name = "review") => JSON.parse(issue(id).metadata?.["sop." + name] ?? "{}");
const fixture = {};
const gate = async title => {
  const item = create(title, fixture.dev);
  const trigger = comment(item.id, `[@Developer](mention://agent/${fixture.dev}) Open gate`);
  await wait(() => state(item.id).questionnaire?.que_comment_id);
  return { ...item, trigger: trigger.id };
};

async function post(path, body, token) {
  const response = await fetch(api + path, {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
  });
  assert(response.ok, path + " " + response.status);
  return response;
}

async function setup() {
  const auth = { email, code: process.env.MULTICA_DEV_VERIFICATION_CODE };
  await post("/auth/send-code", auth);
  const { token } = await (await post("/auth/verify-code", auth)).json();
  mkdirSync(".multica", { recursive: true });
  save(".multica/config.json", { token, server_url: api, app_url: web });
  cli("workspace", "create", "--name", "Release test", "--slug", "release-test");
  run("multica", "workspace", "switch", "release-test");
  await post("/api/me/onboarding/complete", {}, token);
  return token;
}

async function normal() {
  const { id } = create("Normal run");
  run("multica", "issue", "metadata", "set", id, "--key", "keep", "--value", "7");
  run("multica", "sop", "dev", "init", ".agents/skills/first-run", "--minimal");
  const step = (...args) => JSON.parse(run("multica", "sop", "run", "first-run", ...args, "--issue", id));
  assert.equal(process.env.MULTICA_ISSUE_ID, undefined);
  assert.equal(step().status, "ready");
  assert.equal(step("finish").status, "FINISHED");
  assert.deepEqual(issue(id).metadata, { keep: 7 });
  console.log("Normal run finished with unrelated metadata intact");
}

const session = await setup();
mkdirSync(".multica/profiles/" + profile, { recursive: true });
cpSync(".multica/config.json", ".multica/profiles/" + profile + "/config.json");
const daemon = spawn("multica", ["--profile", profile, "daemon", "start", "--foreground", "--no-auto-update",
  "--no-auto-reload", "--workspaces-root", join(root, "sessions")], { stdio: "inherit" });
let browser;
try {
  const runtime = () => cli("runtime", "list").find(rt => rt.provider === "claude");
  await wait(runtime);
  const agent = name => cli("agent", "create", "--name", name, "--runtime-id", runtime().id).id;
  fixture.dev = agent("Developer");
  fixture.reviewer = agent("Reviewer");
  save("fixture.json", fixture);
  await normal();
  cpSync(join(import.meta.dirname, "review"), ".agents/skills/review", { recursive: true });
  run("multica", "sop", "dev", "validate", ".agents/skills/review");
  const item = await gate("Cold and warm delivery");
  const imported = cli("skill", "import", "--dir", process.argv[2]);
  cli("agent", "skills", "add", fixture.dev, "--skill-ids", imported.skill.id);
  console.log("Assigned a new bundle while the question was open");
  const preflight = await fetch(web + "/release-test/issues/" + item.identifier, { signal: AbortSignal.timeout(120000) });
  assert.equal(preflight.status, 200, (await preflight.text()).slice(-300));
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
  const context = await browser.newContext();
  await context.addInitScript(value => localStorage.setItem("multica_token", value), session);
  async function page(item, width, hash = "") {
    const p = await context.newPage();
    await p.setViewportSize({ width, height: 920 });
    const response = await p.goto(web + "/release-test/issues/" + item.identifier + hash, { timeout: 120000 });
    assert(response.ok(), "Web returned " + response.status());
    return p;
  }
  const pages = async (primary, other = primary) => Promise.all([page(primary, 1380), page(other, 390)]);
  const answer = async (views, choice, reason) => {
    const radio = view => view.getByRole("radio", { name: choice, exact: true }).last();
    const [desktop] = views;
    for (const view of views) await expect(radio(view)).toBeEnabled({timeout: 30000});
    await radio(desktop).check();
    const form = desktop.locator("form").filter({has: radio(desktop)}).last();
    if (reason) await form.locator("input:not([type=radio])").first().fill(reason);
    await form.locator("button[type=submit]").click();
    for (const view of views) {
      const locked = async () => {
        await expect(radio(view)).toBeChecked({timeout: 30000});
        await expect(radio(view)).toBeDisabled();
        if (reason) await expect(view.locator(`input[value="${reason}"]`).first()).toBeDisabled();
      };
      await locked();
      await view.reload();
      await locked();
    }
  };
  const diagram = id => {
    const found = issue(id).attachments.filter(a => a.artifact_revision);
    assert.equal(found.length, 1);
    return found[0];
  };
  const views = await pages(item);
  const first = state(item.id).questionnaire.que_comment_id;
  const before = diagram(item.id);
  await answer(views, "Approve", "Verified on cold cache");
  await wait(() => state(item.id).status === "confirm" && state(item.id).questionnaire?.que_comment_id !== first);
  const second = state(item.id).questionnaire.que_comment_id;
  const after = diagram(item.id);
  assert.equal(after.id, before.id);
  assert(after.artifact_revision > before.artifact_revision);
  const html = JSON.parse(run("multica", "attachment", "download", after.id, "--output-dir", root));
  assert.match(read(html.path), />review accepted<\/text>/);
  console.log("Cold skill fetch, persisted approval and one revised labeled diagram passed");

  const stale = comment(item.id, "!sop-remote review " + JSON.stringify({
    args: ["approve", "--reason", "stale", "--issue", item.id], que_comment_id: first,
  }), item.trigger);
  const attempts = () => runs(item.id).filter(task => task.trigger_comment_id === stale.id);
  const failed = async count => {
    await wait(() => attempts().filter(task => task.status === "failed").length === count);
    assert(attempts().every(task => task.kind === "remote_sop" && task.error.includes("no longer active")));
    await wait(() => comments(item.id).filter(c => c.parent_id === stale.id).length === count);
    assert.equal(state(item.id).questionnaire.que_comment_id, second);
    assert.equal(read("actions"), "approve\n");
  };
  await failed(1);
  await views[0].getByText("Retry run", { exact: true }).first().click({timeout: 15000});
  await failed(2);
  await answer(views, "Publish");
  await wait(() => !state(item.id).status);
  assert.equal(read("actions"), "approve\npublish\n");
  assert.deepEqual(read("launches").trim().split("\n"), [item.id]);
  console.log("Stale answer and browser retry stayed remote with one diagnostic per attempt and no model");
  for (const view of views) await view.close();

  const target = create("Human reviewer");
  const dispatch = comment(target.id, "Please review");
  fixture.destination = { issue_id: target.id, thread: dispatch.id, id: "", content: "/note Review this." };
  save("fixture.json", fixture);
  const source = await gate("Cross-issue decline");
  const linked = await pages(target, source);
  await answer(linked, "Decline");
  await wait(() => !state(source.id).status);
  assert.equal(read("actions"), "approve\npublish\ndecline\n");
  for (const view of linked) await view.close();
  console.log("Cross-issue decline persisted on both issues");

  const worker = create("Submit candidate", fixture.reviewer);
  const request = comment(worker.id, "/note Candidate request");
  const proposal = create("Receive candidate", fixture.dev);
  fixture.worker = worker.id;
  fixture.source = proposal.id;
  fixture.destination = { issue_id: worker.id, thread: request.id, id: fixture.reviewer,
    content: `[@Reviewer](mention://agent/${fixture.reviewer}) Submit the candidate` };
  save("fixture.json", fixture);
  comment(proposal.id, `[@Developer](mention://agent/${fixture.dev}) Open gate`);
  await wait(() => runs(proposal.id).some(task => task.kind === "remote_sop" && task.status === "completed"));
  const [task] = runs(worker.id);
  assert.equal(task.status, "running");
  writeFileSync("remote-completed", "");
  await wait(() => runs(worker.id).some(run => run.status === "completed"));
  const attemptsForWorker = runs(worker.id);
  assert.equal(attemptsForWorker.length, 1);
  const [completed] = attemptsForWorker;
  assert.equal(completed.id, task.id);
  assert.deepEqual(completed.usage, [{ provider: "claude", model: "claude-sonnet-4-6",
    input_tokens: 100_000, output_tokens: 10_000, cache_read_tokens: 0, cache_write_tokens: 0 }]);
  const submission = JSON.parse(read("submission.json"));
  assert.equal(submission.source_task_id, task.id);
  const question = comments(proposal.id).find(c => c.id === submission.parent_id);
  assert.deepEqual(JSON.parse(question.content.split("\n")[1]).args, ["candidate_ready", "--issue", proposal.id]);
  const delivered = comments(worker.id);
  const forward = delivered.find(c => c.id === task.trigger_comment_id);
  assert.equal(forward.revision, 1);
  assert.equal(forward.content, fixture.destination.content +
    `\n\n[Question](/release-test/issues/${proposal.identifier}#comment-${question.id})`);
  assert.deepEqual(delivered.filter(c => c.parent_id === request.id && c.id !== forward.id)
    .map(c => c.content), [question.content]);
  assert.deepEqual(delivered.filter(c => c.source_task_id === task.id).map(c => [c.parent_id, c.content]),
    [[forward.id, "Candidate submitted"]]);
  const workerPage = await page(worker, 1380, "#comment-" + forward.id);
  await expect(workerPage.locator("[data-sop-source-window]").getByText("Answered", { exact: true })).toBeVisible();
  await expect(workerPage.getByTestId("execution-log-spend")).toHaveText("$0.45");
  await expect(workerPage.getByText("Retry run", { exact: true })).toHaveCount(0);
  await workerPage.close();
  console.log("Forwarded candidate completed once with its reply and usage after remote cleanup");

  const thread = create("Thread ordering", fixture.dev);
  const initial = comment(thread.id, "[@Developer](mention://agent/" + fixture.dev + ") First thread");
  const replies = () => comments(thread.id).filter(c => c.parent_id === initial.id);
  await wait(() => replies().some(c => c.content === "Fixture direct reply"));
  assert.equal(replies().length, 1);
  comment(thread.id, "Later thread");
  const timeline = await pages(thread);
  const order = async first => {
    for (const view of timeline) {
      await view.waitForFunction(label => {
        const text = document.body.innerText;
        const a = text.indexOf("First thread"), b = text.indexOf("Later thread");
        return a >= 0 && b >= 0 && (a < b) === label;
      }, first);
    }
  };
  await order(true);
  comment(thread.id, "Nested reply", replies()[0].id);
  await order(false);
  await Promise.all(timeline.map(view => view.reload()));
  await order(false);
  for (const view of timeline) await view.close();
  console.log("Single direct reply and live thread ordering survived reload");

  const outer = create("Manual integration");
  const parent = comment(outer.id, "Review the demo change");
  const feature = create("Demo feature", fixture.dev);
  fixture.feature = feature.id;
  save("fixture.json", fixture);
  cli("agent", "skills", "add", fixture.reviewer, "--skill-ids", imported.skill.id);
  const origin = join(root, "origin.git");
  const branch = "feat/test/demo";
  const worktree = join("repo", ".git", "featsship", feature.id);
  const git = (dir, ...args) => run("git", "-C", dir, ...args);
  run("git", "init", "-q", "-b", "main", "repo");
  run("git", "init", "-q", "-b", "main", "--bare", origin);
  git("repo", "config", "user.name", "Fixture");
  git("repo", "config", "user.email", email);
  git("repo", "remote", "add", "origin", origin);
  writeFileSync("repo/demo", "base\n");
  writeFileSync("repo/.gitignore", ".agents/\n");
  git("repo", "add", "demo", ".gitignore");
  git("repo", "commit", "-qm", "Base");
  git("repo", "push", "-q", "origin", "main");
  git("repo", "worktree", "add", "-qb", branch, join(root, worktree), "HEAD");
  writeFileSync(join(worktree, "demo"), "change\n");
  git(worktree, "commit", "-qam", "Change demo");
  const revision = git(worktree, "rev-parse", "HEAD");
  cpSync(process.argv[2], join(worktree, ".agents/skills", skill), { recursive: true });
  save("settings.json", {
    repository: origin, manual: true, installed_developer_id: fixture.dev,
    installed_reviewer_id: fixture.reviewer,
    directions: [{ name: "test", scope: "demo", test_command: "grep -qx change demo", questions: ["Does demo change?"] }],
  });
  save("batch.json", {
    source: { issue_id: outer.id, filename: "settings.json" }, main_issue_id: outer.id,
    dispatch_thread: parent.id, issues: [{ branch }],
  });
  cli("issue", "update", outer.id, "--attachment", "settings.json", "--attachment", "batch.json");
  run("multica", "issue", "metadata", "set", feature.id, "--key", "featssship.delegation",
    "--type", "string", "--value", JSON.stringify({ issue_id: outer.id, filename: "batch.json", index: 0 }));
  comment(feature.id, "[@Developer](mention://agent/" + fixture.dev + ") Exercise feature");
  const phase = () => state(feature.id, skill).status;
  await wait(() => phase() === "manual_approve");
  assert.equal(git(origin, "show", "main:demo"), "base");
  const manual = await pages(outer, feature);
  const approve = manual[0].getByRole("radio", {name:"approve", exact:true}).last();
  await approve.check({timeout: 20000});
  await manual[0].locator("form:has(input:checked) button[type=submit]").last().click();
  await wait(() => phase() === "done");
  assert.equal(git(origin, "rev-parse", "main"), revision);
  assert.equal(git("repo", "rev-parse", "main"), revision);
  console.log("Manual review advanced only the fixture repository to the approved revision");
  const rework = manual[1].getByRole("radio", {name: /Request rework/}).last();
  await rework.check({timeout: 20000});
  const amend = manual[1].locator("form:has(button[type=submit])").last();
  await amend.locator("input:not([type=radio])").first().fill("Revise demo");
  await amend.locator("button[type=submit]").click();
  await wait(() => phase() === "amending");
  assert.equal(git(worktree, "rev-parse", "HEAD"), revision);
  console.log("Rework reopened the delivered revision in its feature worktree");
} finally {
  daemon.kill();
  await browser?.close();
}
