# Domain Docs

How the engineering skills should read this repo's domain documentation.

## Before exploring, read these

- `CLAUDE.md`: the project spec.
- `GLOSSARY.md` at the repo root, for domain terms.
- `docs/DECISIONS.md`: read the entries that touch the area you're working in.

If `GLOSSARY.md` doesn't exist, proceed silently. `/domain-modeling` creates it
when terms are actually settled.

## Recording decisions

Append to `docs/DECISIONS.md`. Do not create `docs/adr/`. Entry format:

    ## <decision>
    Context / Options considered / Chosen + why / Trade-off accepted

## Use the glossary's vocabulary

Name domain concepts as `GLOSSARY.md` defines them. If a concept is missing,
either reconsider the term or note the gap for `/domain-modeling`.

## Flag decision conflicts

If your output contradicts an entry in `docs/DECISIONS.md`, say so explicitly
instead of silently overriding it.
