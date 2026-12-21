"""蓝图契约骨架与归一：empty_blueprint / normalize_blueprint / 契约章读取 / 深合并。"""

from app.services.story_progress import DIMENSIONS, outline_drift, tracks_for

CHAPTER_CARD_STR_FIELDS = (
    *DIMENSIONS,
    "role",
    "purpose",
    "start_state",
    "end_state",
    "suspense_hook",
    "pov_character",
)
CHAPTER_CARD_LIST_FIELDS = (
    "key_events",
    "must_avoid",
)
CHAPTER_CARD_FIELDS = (*CHAPTER_CARD_STR_FIELDS, *CHAPTER_CARD_LIST_FIELDS)


def _clean_str(value: object, max_len: int = 320) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:max_len]


def _clean_str_list(value: object, *, max_items: int = 8, max_len: int = 160) -> list[str]:
    if value is None:
        return []
    raw_items: list[object]
    if isinstance(value, str):
        raw_items = [part.strip(" -•·\t") for part in value.replace("；", "\n").splitlines()]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        text = _clean_str(item, max_len)
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= max_items:
            break
    return out


def extract_chapter_card(chapter: dict | None) -> dict:
    """从章节点提取结构化卡片和冲突字段，缺省安全归一（不改动原 dict）。"""
    node = chapter if isinstance(chapter, dict) else {}
    return {
        **{key: _clean_str(node.get(key), 160) for key in DIMENSIONS},
        "role": _clean_str(node.get("role"), 60),
        "purpose": _clean_str(node.get("purpose"), 320),
        "start_state": _clean_str(node.get("start_state"), 220),
        "end_state": _clean_str(node.get("end_state"), 220),
        "key_events": _clean_str_list(node.get("key_events"), max_items=8, max_len=160),
        "must_avoid": _clean_str_list(node.get("must_avoid"), max_items=8, max_len=160),
        "suspense_hook": _clean_str(node.get("suspense_hook"), 240),
        "pov_character": _clean_str(node.get("pov_character"), 60),
    }


def normalize_chapter_card_input(card: dict | None) -> dict:
    """清洗前端或 LLM 提交的章卡片字段，仅保留合法键。"""
    raw = card if isinstance(card, dict) else {}
    out: dict = {}
    for key in CHAPTER_CARD_STR_FIELDS:
        if key in raw:
            limit = 60 if key in ("role", "pov_character") else 320 if key == "purpose" else 240
            out[key] = _clean_str(raw.get(key), limit)
    for key in CHAPTER_CARD_LIST_FIELDS:
        if key in raw:
            out[key] = _clean_str_list(raw.get(key), max_items=8, max_len=160)
    return out


def empty_blueprint(length_type: str = "long") -> dict:
    """空蓝图骨架（四形态共用：长篇篇→卷→章；中篇/短篇直章；短剧阶段→集）。"""
    return {
        "version": 1,
        "length_type": length_type,
        "spec": {
            "genre": "",
            "total_chapters": 0,
            "target_words": 0,
            "pov": "",
            "core_experience": "",
            "profile_id": "",
        },
        "premise": "",
        # 故事圣经里的完整故事总览：蓝图只保留一个引用/摘要，完整卡片仍在
        # story_bible.creation_contract，避免两套人物卡各自生长。
        "full_story": "",
        "story_ref": "",
        "value_tracks": [],
        "mysteries": [],
        "rules": [],
        "acts": [],
        "beats": [],
        "foreshadowing": [],
        "characters_state": [],
        "aliases": {},
        "ability_state": [],
        "progress": {
            "written_chapters": 0,
            "current_act": "",
            "current_volume": "",
            "next_entry": "",
            "next_goals": [],
            "forbidden": [],
        },
        "discipline": [],
    }


def normalize_blueprint(blueprint: dict) -> dict:
    """契约形态归一：long 的旧数据 acts[].chapters 迁移为 acts[].volumes[].chapters。

    读取时调用（不落库）：唯一形态 long → 篇→卷→章；short/script → 单 act 平铺。
    已有 volumes 时旧 chapters 按章号去重并入首个卷，不丢数据。
    """
    if "value_tracks" in blueprint:
        blueprint["value_tracks"] = tracks_for(blueprint)
    # 人物状态键归一（对所有形态有效，故放在 long 分支之前）：
    # blueprint_init 早期版本写的是 current_state，而契约与全部读取方
    # （anchors._build_blueprint_anchor、前端 BlueprintModal）读的都是 state，
    # 于是导入书的人物状态在注入与 UI 上都恒空。此处读取时兜底补齐，不迁移 DB
    # —— 与下方 theme→line 同一套「读时归一」策略。
    for c in blueprint.get("characters_state") or []:
        if isinstance(c, dict) and not c.get("state") and c.get("current_state"):
            c["state"] = c["current_state"]

    if blueprint.get("length_type") != "long":
        return blueprint
    for act in blueprint.get("acts") or []:
        # 字段别名归一：蓝图 LLM 常把「本篇主线」写成 theme 而不是 schema 要求的
        # line。_chapter_story 读 theme 尚可，但 story_bootstrap 的蓝图幂等判定
        # 与写章锚点读的是 line —— line 恒空会让「已完整则跳过」失效，每次建书
        # /重试都白跑一次全量蓝图生成。这里做兜底补齐（theme 保留，不丢信息）。
        if not act.get("line") and act.get("theme"):
            act["line"] = str(act["theme"])[:300]
        # 卷级字段保底：模型常省略 goal / next_entry，下游按契约读会踩 KeyError
        for vol in act.get("volumes") or []:
            if not isinstance(vol, dict):
                continue
            vol.setdefault("goal", "")
            vol.setdefault("next_entry", "")
            vol.setdefault("climax", "")
            if not vol.get("name"):
                vol["name"] = str(act.get("name") or "")
            if not vol.get("range"):
                vol["range"] = act.get("range") or [0, 0]
        flat = act.get("chapters") or []
        if not flat:
            continue
        volumes = act.get("volumes") or []
        if not volumes:
            act["volumes"] = [{
                "name": act.get("name") or "",
                "range": act.get("range") or [0, 0],
                "goal": "",
                "climax": act.get("climax") or "",
                "next_entry": "",
                "chapters": flat,
            }]
        else:
            first = volumes[0]
            current = first.get("chapters") or []
            existing = {c.get("number") for c in current}
            first["chapters"] = current + [c for c in flat if c.get("number") not in existing]
        del act["chapters"]
    return blueprint


def _contract_chapters(act: dict, length_type: str) -> list[dict]:
    """契约形态的章级大纲：long 取 acts[].volumes[].chapters，其余取 acts[].chapters。"""
    if length_type == "long":
        chapters: list[dict] = []
        for vol in act.get("volumes") or []:
            chapters.extend(vol.get("chapters") or [])
        # 增量补章的历史数据可能把后续卷写成平铺 chapters；不要因此丢掉
        # 已经生成的章纲。正常写入路径仍会归一成 volumes。
        return chapters or (act.get("chapters") or [])
    return act.get("chapters") or []


def _merge_blueprint(blueprint: dict, data: dict) -> None:
    """归一化合并：progress 深合并（逐字段保底非空），其余顶层字段过滤 None/空。"""
    for k, v in data.items():
        if k not in blueprint:
            continue
        if k == "progress" and isinstance(v, dict):
            base = blueprint["progress"]
            for kk, vv in v.items():
                if vv not in (None, ""):
                    base[kk] = vv
        elif v not in (None, ""):
            blueprint[k] = v


def planning_warnings(blueprint: dict) -> list[str]:
    """建书即可检查规划，提醒与进度分开，避免编辑后沉淀过时警告。"""
    nodes = [node for act in blueprint.get("acts") or []
             for node in _contract_chapters(act, blueprint.get("length_type", "long"))
             if isinstance(node, dict)]
    warning = outline_drift(blueprint, nodes)
    return [warning] if warning else []
