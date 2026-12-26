"""伏笔身份与证据投影。自动回收必须指向本书已有伏笔，并通过正文及独立复核。"""
from __future__ import annotations

import hashlib
import logging
from collections import Counter

from src.services.entity_aggregator import _load_chapter_facts

logger = logging.getLogger(__name__)


def source_digest(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _normalize_fs_name(name: str) -> str:
    """只去外围空白；问题的来历、去向、身份不能被删成同一个名称。"""
    return name.strip()


def invalidate_fs_cache(novel_id: str) -> None:
    # 正文可能在抽取任务完成前已改变，证据投影必须读取当前正文，不缓存结论。
    pass


async def _load_source_texts(novel_id: str, chapter_numbers: set[int]) -> dict[int, str]:
    from sqlalchemy import select
    from shared.models.chapter import Chapter
    from shared.models.analyzer import AnalyzerChapter
    from src.db import main_app_bridge
    from src.db.database import async_session

    story_id = main_app_bridge.to_main_story_id(novel_id)
    if story_id is not None:
        stmt = select(Chapter.chapter_number, Chapter.novel_content).where(
            Chapter.story_id == story_id, Chapter.chapter_number.in_(chapter_numbers),
        )
    else:
        stmt = select(AnalyzerChapter.chapter_num, AnalyzerChapter.content).where(
            AnalyzerChapter.novel_id == novel_id, AnalyzerChapter.chapter_num.in_(chapter_numbers),
            AnalyzerChapter.is_excluded.is_(False),
        )
    async with async_session() as session:
        rows = (await session.execute(stmt)).all()
    return {number: main_app_bridge.html_to_plain(body) if story_id is not None else body or ''
            for number, body in rows}


def _project_foreshadowing(novel_id: str, facts: list, texts: dict[int, str], *, include_trail: bool = False) -> tuple[list[dict], list[dict]]:
    entries: dict[str, dict] = {}
    names: dict[str, str] = {}
    provenance = {f.chapter_id: f.source_digest for f in facts}
    events = []
    for fact in sorted(facts, key=lambda f: f.chapter_id):
        ch = fact.chapter_id
        if fact.novel_id != novel_id:
            continue
        for fs in fact.foreshadowing:
            name = _normalize_fs_name(fs.name)
            if not name:
                continue
            plan_id = str(getattr(fs, "plan_foreshadow_id", "") or "").strip()
            # Explicit identity wins; no substring/content-similarity identity guesses.
            target_id = fs.payoff_of if fs.status == 'paid_off' else fs.canonical_id
            target = entries.get(target_id) if target_id else None
            if target is None and plan_id:
                target = entries.get(plan_id)
            # New evidence-bearing seeds need an explicit prior ID to advance
            # a prior question. Two notes may share a label but be different
            # objects/questions; name similarity is not identity evidence.
            identity = (
                (target_id or plan_id)
                if target is not None
                else (names.get(name) if fs.seed_evidence is None else None)
            )
            entry = entries.get(identity) if identity else None
            if entry is None:
                # An unmatched paid_off/drop record is not evidence of a new
                # unresolved question. Keep the raw fact for audit, but do not
                # manufacture a pending seed from an already completed episode.
                if fs.status != 'pending':
                    continue
                identity = plan_id or f'{novel_id}:{ch}:{name}'
                if identity in entries:
                    evidence_key = source_digest(fs.seed_evidence or fs.content)[:12]
                    identity = f'{identity}:{evidence_key}'
                entry = entries[identity] = {
                    'name': name, 'canonical_name': name, 'canonical_id': identity,
                    'plan_foreshadow_id': plan_id or None,
                    'source_chapter': ch if ch > 0 else None, 'content': fs.content,
                    'status': 'pending', 'first_chapter': ch, 'last_chapter': ch,
                    'first_written_chapter': ch if ch > 0 else None,
                    'last_payoff_chapter': None, 'payoff_evidence': '', 'resolution': '',
                    'related': [], 'chapter_count': 0, 'review_reasons': [],
                }
                names[name] = identity
            # A planning seed gains its identity only when first mentioned in actual prose.
            if entry['source_chapter'] is None and ch > 0 and not entry.get('plan_foreshadow_id'):
                old_id = entry['canonical_id']
                identity = f'{novel_id}:{ch}:{entry["name"]}'
                entries.pop(old_id)
                entries[identity] = entry
                names[entry['name']] = identity
                entry.update(canonical_id=identity, source_chapter=ch, first_written_chapter=ch)
            elif entry['source_chapter'] is None and ch > 0:
                entry['source_chapter'] = ch
                entry['first_written_chapter'] = ch
            previous = entry['status']
            entry['last_chapter'] = max(entry['last_chapter'], ch)
            entry['chapter_count'] += 1
            entry['related'] = sorted(set(entry['related']) | set(fs.related))
            if fs.status == 'paid_off':
                if previous == 'paid_off':
                    continue
                first = entry['source_chapter']
                reason = ''
                if target is not entry or fs.payoff_of not in {
                    entry['canonical_id'], entry.get('plan_foreshadow_id'),
                }:
                    reason = 'missing_or_unknown_payoff_target'
                elif first is None or first >= ch:
                    reason = 'no_prior_written_source'
                elif not fs.payoff_evidence.strip() or not fs.resolution.strip():
                    reason = 'missing_payoff_evidence'
                elif any(not texts.get(n) or not provenance.get(n) or source_digest(texts[n]) != provenance[n] for n in (first, ch)):
                    reason = 'source_changed_or_unverified'
                elif fs.payoff_evidence not in texts[ch]:
                    reason = 'evidence_not_in_chapter'
                elif fs.payoff_source_digest != provenance.get(first):
                    reason = 'payoff_source_version_changed'
                elif not fs.payoff_reviewed:
                    reason = 'semantic_review_unconfirmed'
                if reason:
                    entry['review_reasons'].append(reason)
                elif previous == 'pending':
                    entry.update(status='paid_off', last_payoff_chapter=ch,
                                 payoff_evidence=fs.payoff_evidence, resolution=fs.resolution)
                    _PAYOFF_FAILURE_REASONS = {
                        'missing_or_unknown_payoff_target',
                        'no_prior_written_source',
                        'missing_payoff_evidence',
                        'source_changed_or_unverified',
                        'evidence_not_in_chapter',
                        'payoff_source_version_changed',
                        'semantic_review_unconfirmed',
                    }
                    entry['review_reasons'] = [
                        r for r in entry['review_reasons'] if r not in _PAYOFF_FAILURE_REASONS
                    ]
            elif fs.status == 'dropped':
                # Dropping an unresolved thread is an author decision, not a model shortcut.
                entry['review_reasons'].append('author_confirmation_required')
            if ch > 0:
                kind = ('paid_off' if entry['status'] == 'paid_off' and previous != 'paid_off' else
                        'planted' if ch == entry['source_chapter'] else 'advanced')
                events.append({'chapter': ch, 'name': entry['name'], 'canonical_id': entry['canonical_id'],
                               'status': entry['status'], 'prev_status': previous if entry['chapter_count'] > 1 else None,
                               'kind': kind})
                if include_trail:
                    # A rejected payoff is a review item, never a new confirmed event.
                    quote = fs.payoff_evidence if kind == 'paid_off' else fs.seed_evidence
                    entry.setdefault('trail', []).append({
                        'chapter': ch,
                        'kind': 'review' if fs.status != 'pending' and kind != 'paid_off' else kind,
                        'summary': fs.resolution if kind == 'paid_off' else fs.content,
                        'quote': quote if quote and quote in texts.get(ch, '') else '',
                    })
    result = list(entries.values())
    for entry in result:
        entry['review_reasons'] = sorted(set(entry['review_reasons']))
    result.sort(key=lambda e: (e['status'] != 'pending', -e['last_chapter']))
    return result, events


async def _projection(novel_id: str, include_planned: bool, chapter_end: int | None = None, *, verified_only: bool = False, include_trail: bool = False):
    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end,
        **({'verified_only': True} if verified_only else {}))
    facts = [f for f in facts if (include_planned or f.chapter_id > 0) and (chapter_end is None or f.chapter_id <= chapter_end)]
    texts = {}
    needed = set()
    for fact in facts:
        for fs in fact.foreshadowing:
            if include_trail and fact.chapter_id > 0 and fs.seed_evidence:
                needed.add(fact.chapter_id)
            parts = (fs.payoff_of or '').split(':', 2)
            if fs.status == 'paid_off' and len(parts) == 3 and parts[0] == novel_id and parts[1].isdigit():
                needed.update((fact.chapter_id, int(parts[1])))
    if needed:
        try:
            texts = await _load_source_texts(novel_id, needed)
        except Exception:
            logger.warning('伏笔正文核验不可用，保留待核状态 novel=%s', novel_id)
    return _project_foreshadowing(novel_id, facts, texts, include_trail=include_trail)


async def get_foreshadowing_list(novel_id: str, *, include_planned: bool = True, chapter_end: int | None = None,
                              verified_only: bool = False, include_trail: bool = False) -> list[dict]:
    result, _ = await _projection(novel_id, include_planned, chapter_end, include_trail=include_trail,
        **({'verified_only': True} if verified_only else {}))
    from src.db import entity_override_store
    overrides = await entity_override_store.load_overrides(novel_id)
    manual = {o.get('override_key'): (o.get('override_json') or {}).get('status')
              for o in overrides if o.get('override_type') == 'foreshadowing_status'}
    name_counts = Counter(item['name'] for item in result)
    for item in result:
        status = manual.get(item['canonical_id'])
        if status is None and name_counts[item['name']] == 1:
            status = manual.get(item['name'])
        if status in ('pending', 'paid_off', 'dropped'):
            item['status'] = status
            item['status_source'] = 'author'
    return result


async def get_foreshadowing_events(novel_id: str) -> list[dict]:
    # Historical events are projections of verified evidence; current manual overrides
    # must not manufacture a payoff in an earlier chapter.
    _, events = await _projection(novel_id, False)
    return events
