<!-- aps-agent-rules: start f55540fc5da9596de29fe4dbb6eaa3faaa0cceb9; generated, edit in APS-Conecta/.github -->
<!-- SPDX-FileCopyrightText: 2026 APS Conecta -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# AGENTS.md: APS-Conecta/territorio

These shared rules are written once in APS-Conecta/.github. The rules of this repo alone sit under "This repo", below the block.

- Language: code, identifiers, comments, tests, commits, PRs and issues are English. Text a person reads is Spanish (es-CL) in «tú». Domain terms keep the spelling `CONTEXT.md` gives them.
- Names: a shipped table, column, route, operation id or API field is never renamed; anything else is renamed only in code the change already touches.
- Change: the smallest change that fixes the root cause. DRY, KISS, YAGNI, SOLID.
- Gate: before a PR, run what CI runs (the "This repo" section lists the commands). A step not run is named in the PR, never reported as passed. Never weaken a gate; fix the input.
- Never hand-edit lockfiles, generated files, or dependency lists outside a ticket that names the dependency.
- One ticket per PR, holding every change its description claims; under 50 added lines of hand-written source (deleted lines don't count; generated output, upstream syncs and text-only rewrites excluded). A text-only rewrite changes only text a person reads (strings, prose and the tests that assert that text), never logic, names or structure.
- Commits and PR titles: English Conventional Commits; trailer `Assisted-by: <agent>:<model>`; author = the identity of `main`'s commits; no `Signed-off-by`; never force-push `main`.
- New files carry SPDX headers (`2026 APS Conecta`, `AGPL-3.0-or-later`).
- Secrets never appear on a command line or in a log.
- Security work starts with the repo's threat model when it has one.
- Cross-repo citations: `APS-Conecta/<repo>#N` and `<repo>#ADR-NNNN`.
- Agent skills: issues on GitHub (`APS-Conecta/territorio`) through `gh`, see `docs/agents/issue-tracker.md`; canonical triage labels, see `docs/agents/triage-labels.md`; `CONTEXT.md` plus `docs/adr/`, see `docs/agents/domain.md`.
- `docs/agents/` and `.github/workflows/aps-agent-rules.yml` are rendered with this block from APS-Conecta/.github: edit them there.
<!-- aps-agent-rules: end -->

## This repo

- Gate before opening a PR, what `ci.yml`, `release.yml`, `aps-agent-rules.yml`, `aps-voice-check.yml` and `aps-loading-check.yml` run, with aps-common cloned beside this repo (`../aps-common`): `make aps-drift`; `make test`; `make lint`; `npm ci`; `make lint-js`; `make test-js`; `make notices`, which builds `js/` first; the org's shared style check at the commit the `style` job of `.github/workflows/ci.yml` pins; the org's agent rules check at the commit `.github/workflows/aps-agent-rules.yml` pins; the org's voice check at the commit and over the paths `.github/workflows/aps-voice-check.yml` names; the org's loading check at the commit `aps-loading-check.yml` pins, over the whole checkout; `make instance-up`, then `make test-integration` and `make test-browser`; then `make instance-clean`. `release.yml`'s pack runs in CI only.
- Seams: server behaviour is tested in the integration suite (`tests/integration/`) against the throwaway instance's real PostgreSQL; UI behaviour in the browser suite (`tools/browser-check.py`) against the same instance. A PR names the seam its test lives at; a test at any other seam is a review finding.
- The browser suite asserts on what the Registry served, not on the screen alone.
- Code style: `make lint-js` (JS and Vue) and `make style` (PHP, Python, shell) check it; `make format` applies it.
- Generated: the aps-common copies `src/aps/`, `vendor/aps/common/src/` and `tests/stubs/OC/Hooks/Emitter.php` (`make aps-sync`); `js/` is `make build` output, ignored and never committed.
