from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.models.chapter_fact import (
    CharacterFact,
    EventFact,
    ItemEventFact,
    OrgEventFact,
    WorldDeclaration,
)
from ._data import _NAME_MIN_LEN, _NAME_MIN_LEN_OTHER, _VALID_CONFIDENCE, _VALID_EVENT_TYPES, _VALID_IMPORTANCE, _VALID_ITEM_ACTIONS, _VALID_ORG_ACTIONS
from ._functions import _clamp_name, _is_generic_person
import logging
logger = logging.getLogger("src.extraction/fact_validator")
_GENERIC_ORG_ENDINGS = (
    "医院", "工厂", "厂", "学校", "小学", "中学", "大学", "公社", "商店",
    "百货店", "饭店", "餐馆", "餐厅", "公司", "车队", "部门", "机构",
    "组织", "生产队", "小队", "大队", "车间", "诊所", "银行",
)
_FAKE_PLACEHOLDER_ORGS = frozenset({
    "红袖章组织", "神秘组织", "黑暗组织", "秘密组织", "幕后组织", "地下组织",
    "组织", "单位", "部门", "机构", "公司", "工厂",
})


def _is_invalid_org_name(name: str) -> bool:
    """过滤领属拼接伪组织（三乐的工厂/林浦的医院）及无实名特征拼凑组织（红袖章组织）。"""
    clean = (name or "").strip()
    if not clean or clean in _FAKE_PLACEHOLDER_ORGS:
        return True
    return "的" in clean and clean.endswith(_GENERIC_ORG_ENDINGS)


class EventMixin:
    def _validate_item_events(
        self, items: list[ItemEventFact]
    ) -> list[ItemEventFact]:
        valid = []
        for item in items:
            name = _clamp_name(item.item_name)
            if len(name) < _NAME_MIN_LEN_OTHER:
                continue
            action = item.action
            if action not in _VALID_ITEM_ACTIONS:
                action = "出现"
            valid.append(
                item.model_copy(update={"item_name": name, "action": action})
            )
        return valid

    def _validate_org_events(
        self, orgs: list[OrgEventFact]
    ) -> list[OrgEventFact]:
        valid = []
        for org in orgs:
            name = _clamp_name(org.org_name)
            if len(name) < _NAME_MIN_LEN_OTHER or _is_invalid_org_name(name):
                continue
            action = org.action
            if action not in _VALID_ORG_ACTIONS:
                action = "其他"
            valid.append(
                org.model_copy(update={"org_name": name, "action": action})
            )
        return valid

    def _validate_events(self, events: list[EventFact]) -> list[EventFact]:
        valid = []
        seen_summaries: set[str] = set()
        for ev in events:
            if not ev.summary or not ev.summary.strip():
                continue
            # Deduplicate by summary text
            summary_key = ev.summary.strip()
            if summary_key in seen_summaries:
                logger.debug("Dropping duplicate event: %s", summary_key[:50])
                continue
            seen_summaries.add(summary_key)

            etype = ev.type if ev.type in _VALID_EVENT_TYPES else "其他"
            importance = ev.importance if ev.importance in _VALID_IMPORTANCE else "medium"
            valid.append(
                ev.model_copy(update={"type": etype, "importance": importance})
            )
        return valid

    def _validate_concepts(self, concepts):
        valid = []
        for c in concepts:
            name = _clamp_name(c.name)
            if len(name) < _NAME_MIN_LEN_OTHER:
                continue
            valid.append(c.model_copy(update={"name": name}))
        return valid

    def _ensure_participants_in_characters(
        self, characters: list[CharacterFact], events: list[EventFact]
    ) -> list[CharacterFact]:
        """Add missing event participants as character entries."""
        char_names = {ch.name for ch in characters}
        # Also check aliases
        for ch in characters:
            char_names.update(ch.new_aliases)

        for ev in events:
            for p in ev.participants:
                p = p.strip()
                if p and p not in char_names and len(p) >= _NAME_MIN_LEN and not _is_generic_person(p, self._genre, known_names=char_names):
                    characters.append(CharacterFact(name=p))
                    char_names.add(p)
                    logger.debug("Auto-added character from event participant: %s", p)
        return characters

    def _validate_world_declarations(
        self, declarations: list[WorldDeclaration]
    ) -> list[WorldDeclaration]:
        """Validate world declarations: check types, deduplicate."""
        valid_types = {"region_division", "layer_exists", "portal", "region_position"}
        valid = []
        for decl in declarations:
            if decl.declaration_type not in valid_types:
                logger.debug(
                    "Dropping world declaration with invalid type: %s",
                    decl.declaration_type,
                )
                continue
            if not isinstance(decl.content, dict) or not decl.content:
                continue
            confidence = decl.confidence if decl.confidence in _VALID_CONFIDENCE else "medium"
            evidence = decl.narrative_evidence[:100] if decl.narrative_evidence else ""
            valid.append(WorldDeclaration(
                declaration_type=decl.declaration_type,
                content=decl.content,
                narrative_evidence=evidence,
                confidence=confidence,
            ))
        return valid
