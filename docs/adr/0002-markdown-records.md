# ADR 0002: One Markdown file per record

Status: accepted. Replaces the file format in ADR 0001; the record fields are unchanged.

## Decision

Format 2 stores each record as a Markdown file named after its id, with its fields in front matter and its main text in the body. Format 1 packs (JSON lists in `.yaml` files) still load and can still be edited. `claimrepo convert` moves a pack from 1 to 2.

## Why

People should be able to read and edit records in the tools they already have, and a change should show up as a small diff.

## Consequences

- The engine reads a small part of YAML, with no dependencies. Anything outside it is an error, not a guess.
- Edits change only the fields that differ, so comments and order survive.
- A pack uses one format. Engines before 0.3 refuse format 2 packs.
- Every Markdown file in `knowledge/` and `work/` must be a record, except `README.md`, so a mistyped one cannot silently disappear.
