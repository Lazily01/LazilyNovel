"""伏笔聚合：从 ChapterFact 汇总全书伏笔，标注状态与章节跨度。

与 entity_aggregator 同源：按章读取 ChapterFact，按伏笔名聚合，
状态随章节演进（最新章节的状态为准），待回收的排最前、埋得越久越靠前。
"""


from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
import logging

from src.services.entity_aggregator import _load_chapter_facts

logger = logging.getLogger(__name__)


# 伏笔名修饰词（前缀/后缀）——LLM 给同一悬念换名字时加的修饰。
# 归一化后按核心词合并："萧炎的三年之约"→"三年之约"、"黑色戒指的秘密"→"黑色戒指"。
_FS_NAME_SUFFIXES = (
    "的秘密", "的真相", "的来历", "的结局", "的后续", "的影响", "的问题",
    "的进展", "的发展", "的身份", "的去向", "的归宿", "的约定", "的压力",
    "的后果", "的威胁", "之谜", "的谜团", "的身世", "的病情", "的争议",
    "的后续发展", "的动向",
)
_FS_NAME_PREFIXES = ("神秘的", "关于", "有关于")


_fs_cache: dict[str, list[dict]] = {}


def invalidate_fs_cache(novel_id: str) -> None:
    """分析完成/数据变化后调用：清伏笔聚合缓存。"""
    _fs_cache.pop(novel_id, None)


def _merge_fs_entry(entry: dict, other: dict, preserve_name: bool = False) -> None:
    """把 other 合并进 entry（other 可为 item 或 entry 形态）。

    status：paid_off 优先（任一变体标回收=已回收，而不是只看最新章）。
    content：取更长的（信息更全）。
    preserve_name：保留 entry 原名（content 相似度合并时不改名）。
    """
    other_first = other.get("first_chapter", other.get("chapter", 0))
    other_last = other.get("last_chapter", other.get("chapter", 0))
    if not preserve_name and len(other.get("content", "")) > len(entry.get("content", "")):
        entry["content"] = other["content"]
    if other.get("status") == "paid_off" and entry.get("status") != "paid_off":
        entry["status"] = "paid_off"
    if other.get("status") == "dropped" and entry.get("status") == "pending":
        entry["status"] = "dropped"
    if other.get("content") and not entry.get("content"):
        entry["content"] = other["content"]
    if other_first:
        entry["first_chapter"] = min(entry["first_chapter"], other_first)
    if other_last:
        entry["last_chapter"] = max(entry["last_chapter"], other_last)
    entry["chapter_count"] += 1
    for r in other.get("related", []):
        if r:
            entry["related"].add(r)


def _normalize_fs_name(name: str) -> str:
    """伏笔名归一化：去常见前后缀修饰词，提取核心词。"""
    n = name.strip()
    for suffix in sorted(_FS_NAME_SUFFIXES, key=len, reverse=True):
        if n.endswith(suffix) and len(n) - len(suffix) >= 2:
            n = n[: -len(suffix)]
            break
    for prefix in _FS_NAME_PREFIXES:
        if n.startswith(prefix) and len(n) - len(prefix) >= 2:
            n = n[len(prefix):]
            break
    return n.strip() or name.strip()


def _content_keywords(content: str) -> set[str]:
    """content 关键词提取（中文按2-gram切分，用于相似度）。"""
    text = content or ""
    if not text:
        return set()
    # 简单 2-gram（中文没有空格分词，2-gram 是通用近似）
    grams = {text[i:i + 2] for i in range(len(text) - 1)}
    return grams


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


async def get_foreshadowing_list(novel_id: str) -> list[dict]:
    """聚合全书伏笔，返回列表（待回收在前）。

    每条：{name, content, status, first_chapter, last_chapter, related, chapter_count}
    status: pending(待回收) / paid_off(已回收) / dropped(已废弃)

    合并策略（解决名字漂移——同一悬念被 LLM 换多个名字重新埋）：
    1. 名字归一化（去"的秘密/的后续"等后缀、"萧炎的"等前缀）
    2. 归一化名包含关系（"三年之约"⊂"萧炎的三年之约"）
    3. content 2-gram Jaccard 相似度 ≥ 0.5 兜底合并
    status 合并：paid_off 优先于 pending（任一变体标回收=已回收）。
    """
    if novel_id in _fs_cache:
        return _fs_cache[novel_id]

    facts = await _load_chapter_facts(novel_id)
    if not facts:
        return []

    # 收集所有伏笔条目（含归一化名）
    items: list[dict] = []
    for fact in facts:
        ch = fact.chapter_id
        for fs in fact.foreshadowing:
            name = (fs.name or "").strip()
            if not name:
                continue
            items.append({
                "name": name,
                "norm": _normalize_fs_name(name),
                "content": fs.content or "",
                "status": fs.status or "pending",
                "chapter": ch,
                "related": fs.related or [],
            })

    # 第一层：归一化名完全匹配合并
    agg: dict[str, dict] = {}
    for it in items:
        key = it["norm"]
        entry = agg.get(key)
        if entry is None:
            agg[key] = entry = {
                "name": it["name"],
                "norm": it["norm"],
                "content": it["content"],
                "status": it["status"],
                "first_chapter": it["chapter"],
                "last_chapter": it["chapter"],
                "related": set(it["related"]),
                "chapter_count": 1,
                "contents": [it["content"]],
            }
        else:
            _merge_fs_entry(entry, it)

    # 第二层：包含关系合并（短名是长名的子串 → 短名恒为 canonical）
    groups = list(agg.values())
    for i, g1 in enumerate(groups):
        if g1.get("_merged"):
            continue
        for g2 in groups[i + 1:]:
            if g2.get("_merged"):
                continue
            n1, n2 = g1["norm"], g2["norm"]
            short, long = (g1, g2) if len(n1) <= len(n2) else (g2, g1)
            if len(short["norm"]) >= 3 and short["norm"] in long["norm"]:
                # 合并 long 到 short（短名恒为 canonical，不被修饰前缀污染）
                _merge_fs_entry(short, long)
                long["_merged"] = True

    groups = [g for g in agg.values() if not g.get("_merged")]

    # 第三层：content 相似度兜底合并（2-gram Jaccard ≥ 0.5）
    final: list[dict] = []
    for g in groups:
        g.setdefault("_kw", _content_keywords(g["content"]))
        matched = None
        for f in final:
            if _jaccard(g["_kw"], f["_kw"]) >= 0.5:
                matched = f
                break
        if matched is not None:
            _merge_fs_entry(matched, g, preserve_name=True)
        else:
            final.append(g)

    result: list[dict] = []
    for e in final:
        result.append({
            "name": e["name"],
            "content": e["content"],
            "status": e["status"],
            "first_chapter": e["first_chapter"],
            "last_chapter": e["last_chapter"],
            "related": sorted(e["related"]),
            "chapter_count": e["chapter_count"],
        })

    # 手动状态覆盖（写作侧作者判定）：analyzer_entity_overrides 里
    # override_type="foreshadowing_status" 的记录优先于自动提取的状态。
    from src.db import entity_override_store

    overrides = await entity_override_store.load_overrides(novel_id)
    manual = {}
    for o in overrides:
        if o.get("override_type") != "foreshadowing_status":
            continue
        status = (o.get("override_json") or {}).get("status")
        if status:
            manual[o.get("override_key") or ""] = status
    if manual:
        for item in result:
            if item["name"] in manual:
                item["status"] = manual[item["name"]]

    # 待回收排最前（最需要提醒），同状态埋得越久越靠前
    result.sort(key=lambda e: (0 if e["status"] == "pending" else 1, -e["last_chapter"]))
    _fs_cache[novel_id] = result
    return result
