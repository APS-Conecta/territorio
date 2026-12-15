# Documentation index — Territorio

Where each document lives and which facts it is the authority for. When two documents seem to state
the same fact, the one named here as its authority wins and the other should link instead.

| Document | Mode | Reader | It is the authority for |
|---|---|---|---|
| [`README.md`](../README.md) | how-to + reference | developer, operator | The repository's Spanish landing: what the app does, its structure and requirements, how to install it, develop it and cut a release |
| [`CONTEXT.md`](../CONTEXT.md) | reference | everyone | **The vocabulary.** Comuna, Territorio, Sector, Feature, Limit, Dataset, and the words to avoid |
| [`adr/`](adr/) | explanation | developer | Decisions, and the reasoning that was live when each was taken |
| [`threat-model.md`](threat-model.md) | reference | developer | What an attacker wants, the entry points and their guards |
| [`AGENTS.md`](../AGENTS.md) | reference | agent | The org's shared agent rules, and under «This repo» the gate, the test seams and the generated files |
| [`design/map-legibility.md`](design/map-legibility.md) | explanation | developer | The mark system: hue, glyph, size, and the contrast the ramp must hold. `tools/ramp-check.py` enforces its arithmetic |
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

> **Note:** ADR numbers are never reused and never renumbered. The CHANGELOG is a dated record:
> it is not rewritten when the world moves, and a correction is added with its own date.
