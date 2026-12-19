# ADR 0001: Minimum semantic representation

Status: accepted, 2026-09-03

## Decision

Represent each semantic object as a JSON-compatible YAML mapping with a stable `id`, enumerated `type`, title, visibility, epistemic metadata, dates, and explicit relationship fields. Validate object shape with JSON Schema plus graph-level ID and relationship checks. Compile source records into canonical sorted JSON and audience-filtered Markdown.

The minimum engine recognizes the generic types needed by an initial pack: people, objectives, preferences, constraints, experiences, projects, repositories, collections, artifacts, tools, procedures, skills, claims, evidence, sources, relationships, organizations, opportunities, applications, interactions, decisions, insights, tasks, milestones, and status events. Domain meaning stays in records and profiles rather than a speculative universal ontology.

Collections group related artifacts without copying them. Tools identify executable capabilities. Procedures describe repeatable workflows, while skills connect procedures, tools, constraints, and expected outputs into reusable agent-facing task knowledge. These types remain descriptive records; claimrepo does not execute arbitrary instructions merely because they are present in a knowledge pack. MCP hosts may retrieve these records, load explicitly registered instructions, and prepare capabilities. Execution additionally requires a server-side runner allowlist, a matching installed adapter, read-only risk classification, and no confirmation requirement.

## Why

The same fact often ends up copied across several documents and generated files, while some source material must stay external. Explicit records with provenance and visibility can distinguish authority from evidence without copying source material.

## Consequences

- The bootstrap parser accepts JSON syntax in `.yaml` files without dependencies.
- Schema validation is intentionally a supported JSON Schema subset; unsupported keywords fail clearly.
- Status history is represented by append-only `status_event` objects.
- Public generation fails closed: non-public records and dangling references are removed, and so are public records that only hidden records refer to.
- Rich YAML, JSON-LD, vectors, and conflict workflows are later extensions.
