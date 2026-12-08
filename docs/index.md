# Documentation index — Territorio

Where each document lives and which facts it is the authority for. When two documents seem to state
the same fact, the one named here as its authority wins and the other should link instead.

| Document | Mode | Reader | It is the authority for |
|---|---|---|---|
| [`README.md`](../README.md) | how-to + reference | developer, operator | The repository's Spanish landing: what the app does, its structure and requirements, how to install it, develop it and cut a release |
| [`CONTEXT.md`](../CONTEXT.md) | reference | everyone | **The vocabulary.** Comuna, Territorio, Sector, Feature, Limit, Dataset, and the words to avoid |
| [`adr/`](adr/) | explanation | developer | Decisions, and the reasoning that was live when each was taken |
| [`threat-model.md`](threat-model.md) | reference | developer | What an attacker wants, the entry points and their guards |
| [`CLAUDE.md`](../CLAUDE.md) | reference | agent | Which agent skill runs what, and what is not enforced by anything |
| [`design/map-legibility.md`](design/map-legibility.md) | explanation | developer | The mark system: hue, glyph, size, and the contrast the ramp must hold. `tools/ramp-check.py` enforces its arithmetic |
| [`../.claude/skills/slice/SKILL.md`](../.claude/skills/slice/SKILL.md) | reference | agent | How one issue is built and landed, end to end |
| [`../.claude/skills/sprint/SKILL.md`](../.claude/skills/sprint/SKILL.md) | reference | agent | Which issues an epic holds, in which order, and what must not happen between them |
| [`../.claude/workflows/decidir.js`](../.claude/workflows/decidir.js) | reference | agent | The three-agent decision protocol — when a design question is genuinely open |
| [`agents/issue-tracker.md`](agents/issue-tracker.md) | reference | agent | That issues and PRDs are GitHub issues, and the `gh` commands for them |
| [`agents/triage-labels.md`](agents/triage-labels.md) | reference | agent | The five triage roles and this tracker's label strings |
| [`agents/domain.md`](agents/domain.md) | reference | agent | Which domain docs to read before exploring the code |
| [`../CHANGELOG.md`](../CHANGELOG.md) | history | developer, operator | What changed, slice by slice |
| [`../THIRD-PARTY-NOTICES.md`](../THIRD-PARTY-NOTICES.md) | reference | operator | Every third-party component in the shipped bundles, and its licence |
| [`../LICENSE`](../LICENSE) | reference | everyone | AGPL-3.0-or-later, the whole text |
| GitHub issues | status | everyone | What is left |

> **Note:** The organisation's contributing doctrine and security policy are not here: they are
> served to every repository from
> [`APS-Conecta/.github`](https://github.com/APS-Conecta/.github), and a local copy would be a
> second owner of the same facts. Org-wide decisions live as ADRs in the suite repository,
> [`APS-Conecta/gestion-aio`](https://github.com/APS-Conecta/gestion-aio/tree/main/docs/adr), and the
> licence on the documentation site's
> [«Licencias»](https://aps-conecta.github.io/documentation/desarrollo/licencias.html) page.

> **Note:** ADR numbers are never reused and never renumbered. `0001` is the oldest decision here
> and one of its premises turned out to be wrong rather than superseded: it claimed a REST surface
> that was never built, and [`0014`](adr/0014-the-cross-app-surface-is-injection-not-rest.md)
> records what replaced it, with `0001` linking forward from its Status.
>
> Dated records — the ADRs and the CHANGELOG — are not rewritten when the world moves. A
> correction is added with its own date, which is why
> [`0004`](adr/0004-openstreetmap-is-tiles-and-offline-imports-only.md) still names the Dataset
> slug it was written with.
