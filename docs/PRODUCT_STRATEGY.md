# 懒人写作 Product Strategy

Status: Approved
Date: 2026-08-13 (revision 2: positioning upgraded from "memory assistant" to "second brain")
Supersedes: 2026-07-31 edition

## Product Name

The product name is **懒人写作**, everywhere in user-facing copy: UI, scripts, docs, and AI prompts. The legacy technical identifier `lazilynovel` (database name, localStorage keys, export format, file names) stays as-is for data compatibility — it is a wire-format contract, not a product name. No aliases, no internal codenames surfaced to users. Historical identifiers that are wire-format contracts (e.g. the legacy export format `lorevista.story.export`) stay as-is for backward compatibility only.

## Product Positioning

**懒人写作 is the second brain for long-form Chinese fiction.**

One sentence: *AI reads your manuscript, builds a living world you can explore, and hands you the right memory the moment you write the next chapter.*

The product separates two jobs that authors constantly mix up:

- **Writing time (写)** — the editor. The author's only job is to move the story forward. 懒人写作 injects the relevant memory quietly so writing is never interrupted.
- **Thinking time (想)** — the world workbench. Encyclopedia, relationship network, timeline, map, factions, conflicts, Q&A. The author explores their own built world like a museum, checks consistency, plans threads, then returns to writing.

Neither is auxiliary. Both are first-class. This dual-mode design is what separates 懒人写作 from both "AI writing tools" (which only care about generating more words) and "note tools" (which organize but never understand).

## Why This Positioning

1. The primary user's pain lives in *thinking time*, not writing time: searching old chapters for a character's eye color, worrying about forgotten foreshadowing, dreading continuity errors across 100k+ characters.
2. The world workbench (encyclopedia / graph / timeline / conflicts) is the product's demonstrated strength — it delivers value the moment analysis completes, independent of the editor.
3. The competitive gap: large platforms race on AI generation (write faster, write more). Nobody is seriously competing on *helping the author remember what they have already written*.

## Primary User

An active Chinese serial-fiction writer who:

- has written at least 100,000 Chinese characters;
- updates at least three times per week;
- repeatedly searches old chapters before writing new ones;
- worries about continuity errors and forgotten foreshadowing.

## Core Promise

Import a long manuscript and, within ten minutes, be able to both:

- **explore** the organized world (characters, relationships, chronology, settings, unresolved threads), and
- **write** the next chapter with the relevant story context already at hand.

The first valuable result should be concrete, grounded in the author's own text, and visible without configuring anything beyond the LLM endpoint.

## Golden Workflow

The product has two loops that feed each other:

```text
【Writing loop】
Write the next chapter
-> check continuity and unresolved threads
-> update story memory
-> continue writing

【Thinking loop】
Open the world workbench
-> explore encyclopedia / relationships / timeline / conflicts
-> spot a gap or plan a thread
-> return to writing with the answer
```

Every primary product decision should shorten or strengthen one of these loops. The two loops share the same story memory — workbench edits (e.g. alias merges, hierarchy fixes) must immediately benefit writing, and vice versa.

## Information Architecture

The primary navigation contains only:

1. **作品 (Works)**: library, recent work, writing progress, import.
2. **长篇写作 (Long-form writing)**: the editor — create, import, continue.
3. **设定 (Story world)**: the workbench — encyclopedia, relationship network, timeline, map, factions, conflicts, Q&A, export.
4. **实验室 (Lab)**: experiments only.

The story world workbench is a first-class navigation target, equal to writing. It is the product's differentiator and must be reachable in one click from both the sidebar and the writing page.

## Product Language

User-facing language should describe outcomes, not infrastructure:

| Internal term | User-facing term |
| --- | --- |
| Knowledge graph | Story memory |
| Build graph | Sync story memory |
| Graph entities | Characters, foreshadowing, relationships, places |
| Graph visualization | Relationship network |
| Analysis engine / analyzer | 作品分析 / 设定 |

Graphiti, Neo4j, embeddings, and token mechanics may appear in advanced diagnostics, but not in the default workflow.

## Lab Freeze Policy (revised 2026-08-13)

The Lab (manga workshop, audiobook/TTS, short-drama script conversion, storyboard export, general-writing templates, standalone AI tools) remains **fix-only, no-new-capabilities**:

- Bug fixes, crash recovery, and regressions in existing Lab features are allowed.
- New features, new output formats, new templates, and new integrations inside the Lab are not allowed.
- A Lab feature may receive new investment only after the core beta metrics (below) meet their targets.

**Change from the 2026-07-31 edition**: the freeze previously implied all non-writing features wait. The revision makes explicit that the **story world workbench (设定) is core, not Lab** — investment in the workbench, story memory extraction quality, and consistency checking is the highest priority, alongside the editor.

## Success Metrics

The initial closed beta will track four metrics:

1. Activation: imported a manuscript and received the first useful result within 10 minutes.
2. Week-one retention: returned to the same work on at least three separate days.
3. Insight acceptance: marked, copied, or acted on a consistency or foreshadowing result — either in the editor or the workbench.
4. Workbench engagement: opened the story world (设定) and navigated to at least two of encyclopedia / relationship network / timeline / conflicts in one session.

## Delivery Boundary

The current release remains local-first and single-user. It must not be exposed directly to the public internet. Multi-user authentication, billing, and hosted model credits are later decisions gated by real retention evidence.

## Priority Order (revised 2026-08-13)

1. Evaluation set for story-memory extraction and consistency checks (precision / false-positive / citation quality) — the gate before inviting the 10 beta writers.
2. First-insight-within-10-minutes activation loop (import → analysis → visible world).
3. Workbench quality: relationship-network and timeline correctness on real manuscripts (the workbench is only as trustworthy as its extraction).
4. Editor-workbench integration: recall the right memory at write time; let workbench edits (alias merge, hierarchy fix) flow back into write-time checks.
5. Manuscript safety: automatic chapter-level version snapshots and one-click full export.
6. One-click desktop installation (Tauri) — the channel through which non-technical writers reach the product.
7. Everything else waits.

## Open Decisions (carry-over)

- Whether the workbench should support **manual world-building** (author-authored entries without an import) — this would move 懒人写作 from "analysis of what exists" toward "planning what comes next", and is a positioning fork to revisit after beta evidence.
- Multi-user and cloud deployment remain gated on retention evidence.
