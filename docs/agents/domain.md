# Domain Docs

This repo uses a single-context domain documentation layout.

## Before exploring, read these

- `GLOSSARY.md` at the repo root, when present
- Relevant architectural decision records under `docs/adr/`, when present

If these files don't exist, proceed silently. Don't flag their absence or suggest creating them upfront. The `/domain-modeling` skill creates them lazily when terms or decisions actually get resolved.

## File structure

```text
/
├── GLOSSARY.md
└── docs/
    └── adr/
        └── 0001-<decision>.md
```

## Use the glossary's vocabulary

When your output names a domain concept in an issue title, refactor proposal, hypothesis, or test name, use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, reconsider whether you're inventing language the project doesn't use, or note a real gap for `/domain-modeling`.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding it. Identify the ADR, the conflict, and why the decision should be revisited.
