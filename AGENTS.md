# Project Instructions

## Script Configuration

When creating or updating standalone scripts, especially batch/data-processing scripts, expose the main runtime parameters in a clearly named editable config block near the top of the file, such as `USER_CONFIG`. Include paths, model/API settings, concurrency, limits, filtering options, and dry-run/force flags when relevant. Command-line arguments should still be supported and should override the editable defaults.

## Codex Model Roles

- Sol owns requirements understanding, architecture and method design, task routing, and final acceptance, and remains accountable for the result.
- Terra executes tasks whose scope has been defined by Sol. If execution requires changing the approach or expanding scope, return the decision to Sol.
- Sol decides whether to use Terra based on task complexity: handle simple tasks directly and automatically delegate only suitable execution work to Terra.
- Prefer the smallest implementation that satisfies the request. Avoid over-design and over-development simply because a more capable model is in use; Sol must validate Luna's work before treating it as complete.

## Agent skills

### Issue tracker

Track issues and specs as local Markdown files under `.scratch/<feature-slug>/`. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the five default canonical triage labels. See `docs/agents/triage-labels.md`.

### Domain docs

Use a single-context layout with root `GLOSSARY.md` and `docs/adr/`, read only when present. See `docs/agents/domain.md`.
