"""流程模板（对标白梦/蛙蛙的「工作流模板」形态）。

内容单一事实源 = `docs/WORKFLOW_TEMPLATES.md`（10 个模板，按懒人写作的真实入口写的），
本模块只做**解析与入库**，不复制内容 —— 文档改了，启动时自动跟着更新。

与「风格模板」（prompt_presets.official_presets，注入文风层）的区别：
流程模板是**任务型指令**，选中后作为一条消息发给副笔，驱动整本书的推进
（一键成书 / 番茄爆款启动 / 补齐细纲 / 去 AI 味精修 …）。
"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger("services.workflow_presets")

_TAG = "流程模板"
# 文档在仓库根 docs/（backend 的上一层），不在 backend/docs —— 多试几个候选更稳
_DOC_CANDIDATES = [
    Path(__file__).resolve().parents[3] / "docs" / "WORKFLOW_TEMPLATES.md",
    Path(__file__).resolve().parents[2] / "docs" / "WORKFLOW_TEMPLATES.md",
]


def _doc_path() -> Path | None:
    for p in _DOC_CANDIDATES:
        if p.exists():
            return p
    return None

# 按「## N. 名称」分段后逐段解析（一次性正则会被跨段贪婪吞掉）
_HEADING = re.compile(r"^##\s+\d+\.\s+(?P<name>.+?)\s*$", re.M)
_FENCE = re.compile(r"```text\n(?P<content>.*?)\n```", re.S)

def _parse_meta(meta: str) -> dict[str, str]:
    """把 `**篇幅**：长篇 ｜ **类型**：全流程 ｜ **标签**：a,b` 解析成字典。"""
    out: dict[str, str] = {}
    for line in (meta or "").splitlines():
        line = line.strip().lstrip("*").strip()
        if not line:
            continue
        for part in line.split("｜"):
            if "：" in part:
                k, _, v = part.partition("：")
                out[k.strip("* ").strip()] = v.strip("* ").strip()
    return out


def workflow_presets() -> list[dict]:
    """解析文档为模板清单 [{name, description, content, tags}]；解析失败返回 []。"""
    path = _doc_path()
    if path is None:
        logger.warning("流程模板文档缺失（找过 %s）", [str(p) for p in _DOC_CANDIDATES])
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 文档缺失不应阻塞启动
        logger.warning("流程模板文档读取失败：%s", exc)
        return []

    heads = list(_HEADING.finditer(text))
    out: list[dict] = []
    for i, h in enumerate(heads):
        name = h.group("name").strip()
        body = text[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        fm = _FENCE.search(body)
        if not fm:
            continue
        content = fm.group("content").strip()
        if not name or not content:
            continue
        meta = _parse_meta(body[: fm.start()])
        desc_bits = [f"{k}{v}" for k, v in meta.items() if k in ("篇幅", "类型", "对标")]
        out.append({
            "name": name[:100],
            "description": ("｜".join(desc_bits) or "流程模板")[:500],
            "content": content,
            "tags": ",".join(filter(None, [_TAG, meta.get("标签", ""), meta.get("类型", "")]))[:200],
        })
    return out


def ensure_workflow_presets(db) -> int:
    """启动时把流程模板 upsert 进 prompt_templates（官方模板，按 name 更新内容）。"""
    from app.models.prompt_template import KIND_OFFICIAL, PromptTemplate

    presets = workflow_presets()
    if not presets:
        return 0
    existing = {
        t.name: t
        for t in db.query(PromptTemplate)
        .filter(PromptTemplate.kind == KIND_OFFICIAL, PromptTemplate.tags.like(f"%{_TAG}%"))
        .all()
    }
    added = 0
    for p in presets:
        row = existing.get(p["name"])
        if row is None:
            db.add(PromptTemplate(
                name=p["name"], description=p["description"], content=p["content"],
                tags=p["tags"], kind=KIND_OFFICIAL, creator_id=None,
            ))
            added += 1
        else:
            row.description, row.content, row.tags = p["description"], p["content"], p["tags"]
    db.commit()
    if added:
        logger.info("流程模板入库：新增 %d 个（共 %d 个）", added, len(presets))
    return len(presets)
