---
name: multica-rsi-release-check
description: Verify an RSI upstream integration or release candidate with the isolated live regression suite.
metadata: {sop: symbolic}
---

Run this procedure from the candidate checkout before approving an upstream integration or publishing an RSI release. Use an RSI CLI with an issue context. Supply `--issue <id>` on both commands outside a task.

```sh
multica sop run multica-rsi-release-check
multica sop run multica-rsi-release-check verify
```

Only `FINISHED` passes. Resolve the reported failure and repeat `verify` on the corrected candidate. The procedure never publishes the candidate.

Use the repository's Go and Node versions, a private frozen pnpm install, Playwright Chromium, Python 3, Graphviz and the PostgreSQL server tools (`initdb` and `pg_ctl`) on PATH. Run as a non-root user. The suite allocates loopback ports, a temporary database, a separate CLI home and a local bare Git origin. It simulates the provider executable and runs the real CLI, server, daemon, browser and installed featssship controller.

The default controller is `.agents/skills/multica-featssship-develop-review`. Set `FEATSSSHIP_SKILL` to its installed directory if needed. For worktrees nested under `.git` where Next.js cannot compile, set `RSI_CLIENT_ROOT` to a private copy of this candidate with identical frontend sources and installed dependencies. Set `CHROMIUM` only to use a local browser executable. For a detailed failure trace, run `python3 tests/rsi/run.py` directly.
