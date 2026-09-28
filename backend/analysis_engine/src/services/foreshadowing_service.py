"""伏笔聚合：从 ChapterFact 汇总全书伏笔，标注状态与章节跨度。

与 entity_aggregator 同源：按章读取 ChapterFact，按伏笔名聚合，
状态随章节演进；自动「已收」至少需要更早正文中的同一伏笔提及。
待回收的排最前、埋得越久越靠前。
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
    "的后续发展", "的动向", "的内容", "的线索", "的含义", "的指示",
)
_FS_NAME_PREFIXES = ("神秘的", "关于", "有关于")


_fs_cache: dict[tuple[str, bool], list[dict]] = {}


def invalidate_fs_cache(novel_id: str) -> None:
    """分析完成/数据变化后调用：清伏笔聚合缓存。"""
    _fs_cache.pop((novel_id, True), None)
    _fs_cache.pop((novel_id, False), None)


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
    earlier, later = entry.get("first_written_chapter"), other.get("first_written_chapter")
    if later is not None and (earlier is None or later < earlier):
        entry["first_written_chapter"] = later
    earlier, later = entry.get("last_payoff_chapter"), other.get("last_payoff_chapter")
    if later is not None and (earlier is None or later > earlier):
        entry["last_payoff_chapter"] = later
    if other.get("content") and not entry.get("content"):
        entry["content"] = other["content"]
    if other.get("payoff_evidence") and not entry.get("payoff_evidence"):
        entry["payoff_evidence"] = other["payoff_evidence"]
    if other.get("resolution") and not entry.get("resolution"):
        entry["resolution"] = other["resolution"]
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
    # 极短模板句（如“计划第1章埋下”）共享多数 2-gram，但并非同一伏笔。
    # 名字归一化已覆盖短文本的确定性合并；模糊合并只处理有足够信息量的描述。
    if len(a) < 8 or len(b) < 8:
        return 0.0
    return len(a & b) / len(a | b)


async def get_foreshadowing_list(
    novel_id: str, *, include_planned: bool = True, chapter_end: int | None = None,
) -> list[dict]:
    """聚合全书伏笔，返回列表（待回收在前）。

    每条：{name, content, status, first_chapter, last_chapter, related, chapter_count}
    status: pending(待回收) / paid_off(已回收) / dropped(已废弃)

    合并策略（解决名字漂移——同一悬念被 LLM 换多个名字重新埋）：
    1. 名字归一化（去"的秘密/的后续"等后缀、"萧炎的"等前缀）
    2. 归一化名包含关系（"三年之约"⊂"萧炎的三年之约"）
    3. content 2-gram Jaccard 相似度 ≥ 0.5 兜底合并
    status 合并：只有更早的已写章确有提及，后章 paid_off 才算自动回收；
    第 0 章规划不算正文证据。同章首次提及即回收先保守显示 pending，
    但若后章真正回收仍可升级。作者手动状态覆盖不受此门槛限制。
    """
    cache_key = (novel_id, include_planned)
    if chapter_end is None and cache_key in _fs_cache:
        return _fs_cache[cache_key]

    facts = await _load_chapter_facts(novel_id, chapter_end=chapter_end)
    if not facts:
        return []

    # 收集所有伏笔条目（含归一化名）
    items: list[dict] = []
    for fact in facts:
        ch = fact.chapter_id
        if ch == 0 and not include_planned:
            continue
        for fs in fact.foreshadowing:
            name = (fs.name or "").strip()
            if not name:
                continue
            status = fs.status or "pending"
            norm = _normalize_fs_name(name)
            source_ch = ch if ch > 0 and status != "dropped" else getattr(fs, "source_chapter", None)
            items.append({
                "name": name,
                "norm": norm,
                "canonical_id": f"{novel_id}:{source_ch or 0}:{norm}",
                "content": fs.content or "",
                "status": status,
                "chapter": ch,
                "first_written_chapter": ch if ch > 0 and status != "dropped" else None,
                "last_payoff_chapter": ch if ch > 0 and status == "paid_off" else None,
                "payoff_evidence": getattr(fs, "payoff_evidence", "") or "",
                "resolution": getattr(fs, "resolution", "") or "",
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
                "canonical_id": it["canonical_id"],
                "content": it["content"],
                "status": it["status"],
                "first_chapter": it["chapter"],
                "last_chapter": it["chapter"],
                "first_written_chapter": it["first_written_chapter"],
                "last_payoff_chapter": it["last_payoff_chapter"],
                "payoff_evidence": it["payoff_evidence"],
                "resolution": it["resolution"],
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
        status = e["status"]
        first, payoff = e["first_written_chapter"], e["last_payoff_chapter"]
        source_chapter = first if first is not None else (e["first_chapter"] if e["first_chapter"] > 0 else None)
        canonical_id = f"{novel_id}:{source_chapter or 0}:{e['norm']}"

        # 契约约束：
        # 1. 只有更早正文（first < payoff）明确埋下，后章 paid_off 才算自动回收
        # 2. 同章首提或来源章 >= 回收章一律保守降级为 pending，防止误收
        if status == "paid_off":
            if first is None or payoff is None or first >= payoff:
                status = "pending"

        result.append({
            "name": e["name"],
            "canonical_name": e["norm"],
            "canonical_id": canonical_id,
            "source_chapter": source_chapter,
            "content": e["content"],
            "status": status,
            "first_chapter": e["first_chapter"],
            "last_chapter": e["last_chapter"],
            "first_written_chapter": e["first_written_chapter"],
            "last_payoff_chapter": e["last_payoff_chapter"],
            "payoff_evidence": e.get("payoff_evidence", ""),
            "resolution": e.get("resolution", ""),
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
            elif item.get("canonical_id") and item["canonical_id"] in manual:
                item["status"] = manual[item["canonical_id"]]

    # 待回收排最前（最需要提醒），同状态埋得越久越靠前
    result.sort(key=lambda e: (0 if e["status"] == "pending" else 1, -e["last_chapter"]))
    if chapter_end is None:
        _fs_cache[cache_key] = result
    return result
