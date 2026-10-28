"""Versioned book backup contract and the book-owned relational records.

The HTTP router owns archive files and manuscript/image import. This module
owns the additional writing state. Only the tables below may cross the backup
boundary; accounts, API keys, billing and executable jobs never do.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import uuid
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, Field, StrictInt, ValidationError, model_validator
from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, Integer, String, select
from sqlalchemy.orm import Session
from sqlalchemy.types import TypeDecorator
from pgvector.sqlalchemy import Vector

from app.exceptions import BadRequest
from shared.database import Base
from shared.models.story import Story

FORMAT = 'lazilynovel.story.export'
VERSION = 3
STORY_FIELDS = ('length_type', 'perspective', 'audience', 'genre', 'plots', 'moods', 'era',
                'style_constraint', 'style_template_id', 'created_at', 'updated_at')
CHAPTER_FIELDS = ('volume_id', 'content_version', 'facts_content_hash', 'created_at', 'updated_at')


class PackedMessage(BaseModel):
    role: Literal['user', 'assistant', 'system']
    content: str
    created_at: datetime.datetime | None = None


class PackedImage(BaseModel):
    image_number: int = Field(gt=0)
    image_path: str | None = None
    prompt: str = ''
    created_at: datetime.datetime | None = None


class PackedGroup(BaseModel):
    key: str | None = None
    name: str = Field(default='设定组', max_length=120)
    character_profiles: str = ''
    ref_images: list[str] = Field(default_factory=list)


class PackedChapter(BaseModel):
    source_id: int | None = Field(default=None, gt=0)
    chapter_number: int = Field(gt=0)
    title: str | None = Field(default='', max_length=255)
    novel_content: str = ''
    content_source: str | None = Field(default=None, max_length=20)
    scenes_text: str = ''
    character_profiles: str = ''
    asset_group_key: str | None = None
    color_mode: Literal['bw', 'color'] | None = None
    image_count: int | None = None
    created_at: datetime.datetime | None = None
    updated_at: datetime.datetime | None = None
    volume_id: int | None = Field(default=None, gt=0)
    content_version: int = Field(default=1, ge=1)
    facts_content_hash: str | None = Field(default=None, max_length=64)
    messages: list[PackedMessage] = Field(default_factory=list)
    ref_images: list[str] = Field(default_factory=list)
    images: list[PackedImage] = Field(default_factory=list)


class PackedStory(BaseModel):
    source_id: int | None = Field(default=None, gt=0)
    title: str = Field(default='Imported Story', min_length=1, max_length=255)
    description: str = ''
    character_profiles: str = ''
    cover_image: str | None = None
    ref_images: list[str] = Field(default_factory=list)
    asset_groups: list[PackedGroup] = Field(default_factory=list)
    chapters: list[PackedChapter] = Field(default_factory=list)
    length_type: str | None = Field(default='long', max_length=20)
    perspective: str | None = Field(default='third', max_length=20)
    audience: str | None = Field(default='all', max_length=20)
    genre: str | None = Field(default='', max_length=40)
    plots: list | None = None
    moods: str | None = ''
    era: str | None = Field(default='', max_length=40)
    style_constraint: str | None = None
    style_template_id: int | None = Field(default=None, gt=0)
    created_at: datetime.datetime | None = None
    updated_at: datetime.datetime | None = None


class StoryPackage(BaseModel):
    format: Literal['lazilynovel.story.export', 'lorevista.story.export']
    version: StrictInt = Field(ge=1, le=VERSION)
    story: PackedStory
    related: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)

    @model_validator(mode='after')
    def unique_members(self):
        chapters = self.story.chapters
        if len({c.chapter_number for c in chapters}) != len(chapters):
            raise ValueError('章节编号重复')
        keys = [g.key for g in self.story.asset_groups if g.key is not None]
        if len(set(keys)) != len(keys):
            raise ValueError('设定组标识重复')
        if any(c.asset_group_key and c.asset_group_key not in keys for c in chapters):
            raise ValueError('章节引用了不存在的设定组')
        if self.version >= 3:
            ids = [c.source_id for c in chapters]
            if self.story.source_id is None or None in ids or len(set(ids)) != len(ids):
                raise ValueError('备份缺少作品或章节标识，或章节标识重复')
            if not set(PackedStory.model_fields).issubset(self.story.model_fields_set):
                raise ValueError('新版作品备份缺少必要元数据')
            if any(not set(PackedChapter.model_fields).issubset(c.model_fields_set) for c in chapters):
                raise ValueError('新版章节备份缺少必要元数据')
        elif self.related:
            raise ValueError('旧版备份不能携带新版关联数据')
        return self


# Graph layout rasters are derived cache. Authored coordinates, facts, vectors,
# corrections, bookmarks and paid fact revisions are retained.
TABLES = frozenset({
    'prompt_templates', 'volumes', 'analysis_results', 'craft_docs', 'script_outlines',
    'ai_conversations', 'ai_messages', 'chapter_revisions', 'analyzer_novels',
    'analyzer_chapters', 'analyzer_chapter_facts', 'analyzer_chapter_fact_revisions',
    'analyzer_conversations', 'analyzer_messages', 'analyzer_user_state', 'analyzer_bookmarks',
    'analyzer_world_structures', 'analyzer_entity_overrides', 'analyzer_entity_dictionary',
    'analyzer_hierarchy_snapshots', 'analyzer_map_user_overrides',
    'analyzer_chapter_embeddings', 'analyzer_entity_embeddings',
})
PRE_CHAPTER_TABLES = frozenset({'prompt_templates', 'volumes'})
OWNER_COLUMNS = frozenset({'user_id', 'creator_id'})


def _json_value(value):
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if hasattr(value, 'tolist'):
        return value.tolist()
    return value


def export_related(db: Session, story: Story) -> dict[str, list[dict]]:
    tables = Base.metadata.tables
    chapters = select(tables['chapters'].c.id).where(tables['chapters'].c.story_id == story.id)
    conversations = select(tables['ai_conversations'].c.id).where(tables['ai_conversations'].c.story_id == story.id)
    analyzer_conversations = select(tables['analyzer_conversations'].c.id).where(
        tables['analyzer_conversations'].c.novel_id == str(story.id))
    result = {}
    for name in sorted(TABLES):
        table = tables[name]
        if name == 'prompt_templates':
            condition = table.c.id == story.style_template_id
        elif name == 'chapter_revisions':
            condition = table.c.chapter_id.in_(chapters)
        elif name == 'ai_messages':
            condition = table.c.conversation_id.in_(conversations)
        elif name == 'analyzer_messages':
            condition = table.c.conversation_id.in_(analyzer_conversations)
        elif 'story_id' in table.c:
            condition = table.c.story_id == story.id
        else:
            condition = table.c.novel_id == str(story.id)
        rows = db.execute(select(table).where(condition).order_by(*table.primary_key.columns)).mappings()
        result[name] = [{key: _json_value(value) for key, value in row.items() if key not in OWNER_COLUMNS} for row in rows]
    return result


def _validated_value(column, value):
    if value is None:
        if not column.nullable:
            raise ValueError('必填字段为空')
        return None
    kind = column.type.impl if isinstance(column.type, TypeDecorator) else column.type
    if isinstance(kind, DateTime):
        if not isinstance(value, str):
            raise ValueError('时间格式无效')
        return datetime.datetime.fromisoformat(value)
    if isinstance(kind, Boolean):
        valid = type(value) is bool
    elif isinstance(kind, Integer):
        bits = 64 if isinstance(kind, BigInteger) else 32
        valid = type(value) is int and -(2 ** (bits - 1)) <= value < 2 ** (bits - 1)
    elif isinstance(kind, Float):
        valid = type(value) in (int, float) and math.isfinite(value)
    elif isinstance(kind, String):
        valid = isinstance(value, str) and (not kind.length or len(value) <= kind.length)
    elif isinstance(kind, JSON):
        valid = isinstance(value, dict) if column.name in ('fact_json', 'snapshot_json', 'override_json') else isinstance(value, (dict, list))
    elif isinstance(kind, Vector):
        valid = isinstance(value, list) and len(value) == kind.dim and all(
            type(v) in (int, float) and math.isfinite(v) for v in value)
    else:
        raise ValueError('不支持的字段类型')
    if not valid:
        raise ValueError('字段类型或长度无效')
    return value


def parse_package(manifest) -> StoryPackage:
    try:
        package = StoryPackage.model_validate(manifest)
        if not set(package.related).issubset(TABLES):
            raise ValueError('备份包含不支持的数据表')
        if package.version >= 3 and set(package.related) != TABLES:
            raise ValueError('新版备份缺少关联数据分区')
        for name, rows in package.related.items():
            if len(rows) > 100_000:
                raise ValueError('备份记录过多')
            table = Base.metadata.tables[name]
            allowed = set(table.c.keys()) - OWNER_COLUMNS
            seen = set()
            for row in rows:
                if not set(row).issubset(allowed):
                    raise ValueError('备份包含不支持的字段')
                for column in table.columns:
                    if column.name in OWNER_COLUMNS:
                        continue
                    if column.name in row:
                        row[column.name] = _validated_value(column, row[column.name])
                    elif not column.nullable and not column.default and column.server_default is None:
                        raise ValueError('备份缺少必要字段')
                identity = tuple(row.get(c.name) for c in table.primary_key.columns)
                if None in identity or identity in seen:
                    raise ValueError('备份记录标识缺失或重复')
                seen.add(identity)
        return package
    except (ValidationError, ValueError, TypeError, OverflowError) as exc:
        raise BadRequest('备份清单格式无效，请重新选择完整的作品备份包') from exc


def remap_id(maps: dict, table: str, value):
    if value is None:
        return None
    try:
        return maps[table][value]
    except (KeyError, TypeError) as exc:
        raise BadRequest('备份中的关联记录缺失，未恢复任何作品') from exc


def _remap_fact(snapshot: dict, story_id: int):
    from app.core.analysis_engine import ensure_analysis_engine_importable
    ensure_analysis_engine_importable()
    from src.db.chapter_fact_store import _scene_fact_signature
    from src.extraction.chapter_grounding import _source_stage_signature
    from src.models.chapter_fact import ChapterFact

    raw = snapshot['fact_json']
    fact = ChapterFact.model_validate(raw)
    source_signature_valid = fact.source_review_signature == _source_stage_signature(fact)
    scenes = snapshot.get('scenes_json')
    scene_signature_valid = isinstance(scenes, dict) and scenes.get('fact_signature') == _scene_fact_signature(fact)
    fact.novel_id = str(story_id)
    raw['novel_id'] = str(story_id)
    # Remapping an ownership ID is not a new review. Rebind only signatures
    # which were already valid; never certify an invalid or unfinished record.
    if source_signature_valid:
        fact.source_review_signature = _source_stage_signature(fact)
        raw['source_review_signature'] = fact.source_review_signature
    if scene_signature_valid:
        scenes['fact_signature'] = _scene_fact_signature(fact)


def _remap_json(values: dict, name: str, maps: dict, story_id: int):
    if name == 'analyzer_chapter_facts':
        _remap_fact(values, story_id)
    elif name == 'analyzer_chapter_fact_revisions':
        snapshot = values['snapshot_json']
        if isinstance(snapshot.get('fact_json'), dict):
            _remap_fact(snapshot, story_id)
        values['fingerprint'] = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        values['origin_task_id'] = None
    elif name == 'analyzer_entity_overrides' and values['override_type'] == 'fact_correction':
        payload = values['override_json']
        if payload.get('scope') == 'chapter':
            from app.services.scoped_memory_corrections import correction_key, describe_correction
            correction = describe_correction({'override_json': {**payload, 'superseded_by': None},
                                              'override_key': values['override_key']})
            if correction is None:
                raise BadRequest('备份中的章节纠正格式无效')
            payload['chapter_id'] = remap_id(maps, 'chapters', payload.get('chapter_id'))
            values['override_key'] = correction_key(correction['kind'], correction['key'],
                'chapter', correction['field'], chapter_id=payload['chapter_id'], target=correction['target'])


def restore_related(db: Session, package: StoryPackage, story: Story, maps: dict, *, before_chapters: bool) -> None:
    for table in Base.metadata.sorted_tables:
        name = table.name
        if name not in TABLES or (name in PRE_CHAPTER_TABLES) != before_chapters:
            continue
        for row in package.related.get(name, []):
            values = deepcopy(row)
            old_id = values.pop('id', None)
            for column in table.columns:
                if column.name in OWNER_COLUMNS:
                    values[column.name] = story.user_id
                elif column.foreign_keys and values.get(column.name) is not None:
                    foreign = next(iter(column.foreign_keys))
                    values[column.name] = remap_id(maps, foreign.column.table.name, values[column.name])
            if 'novel_id' in values and not table.c.novel_id.foreign_keys:
                values['novel_id'] = remap_id(maps, 'analyzer_novels', values['novel_id'])
            if name == 'analyzer_novels':
                if old_id != str(package.story.source_id):
                    raise BadRequest('作品记忆不属于当前备份')
                values['id'] = str(story.id)
            elif name == 'analyzer_conversations':
                values['id'] = uuid.uuid4().hex
            elif name == 'prompt_templates':
                values.update(kind='custom', is_public=False, usage_count=0)
            elif name == 'analyzer_chapters' and values.get('analysis_status') == 'running':
                values['analysis_status'] = 'pending'
            elif name == 'script_outlines':
                outline = json.loads(values['outline'])
                if isinstance(outline, dict) and outline.get('pending') and not outline.get('failed'):
                    outline.update(failed=True, error='备份中的生成任务已中断，请重新生成')
                    values['outline'] = json.dumps(outline, ensure_ascii=False)
            _remap_json(values, name, maps, story.id)
            statement = table.insert().values(**values)
            if 'id' in table.c:
                new_id = db.execute(statement.returning(table.c.id)).scalar_one()
                maps.setdefault(name, {})[old_id] = new_id
            else:
                db.execute(statement)

    if not before_chapters:
        # Correction replacement links point to sibling rows, so remap them only
        # after every sibling has a new ID (both directions are possible).
        table = Base.metadata.tables['analyzer_entity_overrides']
        for row in package.related.get(table.name, []):
            links = {key: remap_id(maps, table.name, row['override_json'][key])
                     for key in ('supersedes_id', 'superseded_by') if row['override_json'].get(key) is not None}
            if links:
                new_id = maps[table.name][row['id']]
                payload = db.scalar(select(table.c.override_json).where(table.c.id == new_id))
                db.execute(table.update().where(table.c.id == new_id).values(override_json={**payload, **links}))
