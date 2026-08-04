# LazilyNovel Product Strategy

Status: Approved
Date: 2026-07-31
Last amended: 2026-08-05 (Lab freeze policy; product name finalized as LazilyNovel)

## Product Name

The product name is **LazilyNovel**, everywhere: code, scripts, docs, and user-facing copy. No aliases, no internal codenames surfaced to users. Historical identifiers that are wire-format contracts (e.g. the legacy export format `lorevista.story.export`) stay as-is for backward compatibility only.

## Product Focus

LazilyNovel is a long-form memory and consistency assistant for Chinese fiction writers.

It is not positioned as a general AI writing toolbox. Its primary job is to help an author continue a long manuscript without losing track of characters, relationships, chronology, settings, and unresolved foreshadowing.

## Primary User

An active Chinese serial-fiction writer who:

- has written at least 100,000 Chinese characters;
- updates at least three times per week;
- repeatedly searches old chapters before writing new ones;
- worries about continuity errors and forgotten foreshadowing.

## Core Promise

Import a long manuscript and keep writing with the relevant story context already organized.

The first valuable result should appear within ten minutes of import: a concrete character, continuity, chronology, or foreshadowing insight grounded in the author's own text.

## Golden Workflow

```text
Import manuscript
-> organize story memory
-> write the next chapter
-> check continuity and unresolved threads
-> update story memory
-> continue writing
```

Every primary product decision should shorten or strengthen this workflow.

## Information Architecture

The primary navigation contains only:

1. Works: library, recent work, writing progress, import.
2. Long-form writing: create, import, continue, and manage long fiction.
3. Lab: general writing, standalone AI tools, manga, audio, and other experiments.

Experimental features remain available but must not compete with the core workflow in primary navigation or positioning.

### Lab Freeze Policy (effective 2026-08-05)

All Lab features — manga workshop, audiobook/TTS, short-drama script conversion, structured storyboard export, general-writing templates, and standalone AI tools — are frozen under a **fix-only, no-new-capabilities** rule:

- Bug fixes, crash recovery, and regressions in existing Lab features are allowed.
- New features, new output formats, new templates, and new integrations inside the Lab are not allowed.
- No new experimental surface may be added to any navigation.
- A Lab feature may receive new investment only after the core beta metrics (below) meet their targets.

Every engineering hour goes to the golden workflow until the closed-beta evidence exists.

## Product Language

User-facing language should describe outcomes, not infrastructure:

| Internal term | User-facing term |
| --- | --- |
| Knowledge graph | Story memory |
| Build graph | Sync story memory |
| Graph entities | Characters, foreshadowing, relationships, places |
| Graph visualization | Relationship network |

Graphiti, Neo4j, embeddings, and token mechanics may appear in advanced diagnostics, but not in the default writing workflow.

## Success Metrics

The initial closed beta will track four metrics:

1. Activation: imported a manuscript and received the first useful result within 10 minutes.
2. Week-one retention: returned to the same work on at least three separate days.
3. Insight acceptance: marked, copied, or acted on a consistency or foreshadowing result.
4. Writing efficiency: self-reported time spent searching old chapters before and after adoption.

## Twelve-Week Direction

### Weeks 1-2: Focus

- Ship the three-level information architecture.
- Replace infrastructure language with story-memory language.
- Make long-manuscript import the primary onboarding action.

### Weeks 3-4: First Value

- Automatically surface the story-memory status after import.
- Present the first grounded continuity or foreshadowing insight.
- Add clear recovery when model configuration is missing.

### Weeks 5-8: Closed Beta

- Recruit 10 active long-form writers.
- Observe real manuscript imports and next-chapter sessions.
- Record false positives, abandoned steps, and repeated manual work.

### Weeks 9-10: Quality

- Build a repeatable evaluation set for consistency and story-memory extraction.
- Measure precision, false-positive rate, citation quality, and latency.

### Weeks 11-12: Payment Test

- Test a local BYOK annual plan before building a broad SaaS surface.
- Make a multi-user authentication decision only after retention evidence exists.

## Current Delivery Boundary

The current release remains local-first and single-user. It must not be exposed directly to the public internet. Multi-user authentication, billing, and hosted model credits are later decisions gated by real retention evidence.

## Priority Order During the Freeze

1. Evaluation set for story-memory extraction and consistency checks (precision / false-positive / citation quality) — the gate before inviting the 10 beta writers.
2. First-insight-within-10-minutes activation loop.
3. One-click desktop installation (Tauri) — the only channel through which non-technical writers can reach the product.
4. Manuscript safety: automatic chapter-level version snapshots and one-click full export.
5. Everything else waits.
