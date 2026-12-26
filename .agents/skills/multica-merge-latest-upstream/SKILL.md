---
name: multica-merge-latest-upstream
description: Use when integrating the latest stable multica-ai/multica release into Winfred666/multica-RSI, checking whether upstream replaces symbolic SoPs, or verifying an upstream merge before publication.
---

# Merge the latest Multica release

Work directly in a clean feature worktree based on the fork's current main. Reuse the assigned checkout and preserve unrelated edits. Read `AGENTS.md` and `docs/engineering/fork-development.md`. Keep the running installation, daemon profiles and databases untouched.

## Pin the release

Confirm `origin` points to `Winfred666/multica-RSI` and `upstream` to `multica-ai/multica`. Fetch the official tag separately from fork tags. Run from the repository root.

```sh
set -eu
git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
git fetch --no-tags upstream refs/heads/main:refs/remotes/upstream/main
fork=$(git rev-parse origin/main)
tag=$(gh api repos/multica-ai/multica/releases/latest --jq 'select(.draft == false and .prerelease == false) | .tag_name')
git check-ref-format "refs/tags/$tag"
git fetch --no-tags upstream "refs/tags/$tag:refs/upstream-releases/$tag"
release=$(git rev-parse "refs/upstream-releases/$tag^{commit}")
git merge-base --is-ancestor "$release" upstream/main
printf 'Fork %s\nRelease %s %s\n' "$fork" "$tag" "$release"
if git merge-base --is-ancestor "$release" "$fork"; then
  echo 'Already integrated'
else
  base=$(git merge-base "$fork" "$release")
  git log --first-parent --oneline -30 "$base..$release"
  git diff --stat "$base" "$fork"
fi
```

If the latest tag is off main, inspect `gh release list -R multica-ai/multica --exclude-drafts --exclude-pre-releases` and verify the newest published tag reachable from main. Resolve fetch errors before selecting a version. If the fork already includes the target, report the tag and tip without creating a merge.

## Check for a native SoP replacement

Read release notes, source and tests for skill authoring, stateful procedures, human questions, approvals and task dispatch. Trace a submitted answer from the UI to the controller. Status handoffs and app permissions alone do not implement this contract.

- Compare the `multica sop` commands for authoring, validation, docs, execution and recall. Check existing controllers, issue metadata (`sop.<name>`) and linked questions across issues.
- Check invocation permissions, distinct `remote_sop` claims, scoped credentials, skill loading, question identity, failure notes, live updates and persisted answers.
- Keep RSI for any missing behavior. Adopt an equivalent upstream implementation only after proving saved procedures and pending questions migrate and resume exactly once. Use one execution path per decision. Report any remaining gaps.

## Integrate and verify

1. Preview conflicts with `git merge-tree --write-tree "$fork" "$release"`. On the feature branch based on `$fork`, merge the pinned commit with `git merge --no-ff --no-commit "$release"`. Rebase only when explicitly requested. Save the original fork tip locally before rewriting history.
2. Resolve shared code against upstream behavior. Keep the SoP engine in the CLI, task delivery in the server and daemon, views in the shared client, and editable prompts in the startup kit. Check direct replies, app routing, package import and RSI installer targets. Commit the resolved result and review `git diff "$release" HEAD`.
3. Run `node scripts/check-migration-numbers.mjs --base "$fork" --head HEAD` and repeat with `--base upstream/main` to catch unreleased collisions. Preserve applied migrations. Test fresh and upgraded PostgreSQL databases, including a saved decision. Regenerate SQL with `make sqlc` after SQL changes. Run repository checks and the Python tests in the fork guide.
4. Run the [mandatory live regression SoP](../multica-rsi-release-check/SKILL.md) from the candidate checkout. Require `FINISHED` before integration or release. Use loopback ports, a separate CLI home and matching server, CLI, daemon and web builds for independent checks. Follow `docs/SOP_SHOWCASE.md`. Ask a reviewer to build and run both normal and gated procedures using the CLI or headless Playwright. With `MULTICA_ISSUE_ID` unset, verify `--issue` reaches `FINISHED`. Exercise approval, decline, a second question and a cross-issue reply. Confirm stale submissions fail, the controller runs once without a model, and desktop and mobile views update live and stay locked after reload.
5. Verify one direct reply under the triggering comment and both plain and templated prompts. Stop only the test services. Recheck the official release, fork tip and ancestry before publishing. If main advanced, integrate and retest. Push only when authorized. Use a fast-forward for merges. For an authorized rewrite, lease the exact original tip with `--force-with-lease=refs/heads/main:$fork`. Verify the remote commit and CI. Treat deployment and release publication as separate actions.
