"""剧本写作引擎：骨架五件套 → 逐集剧本题（节拍流格式）。

REST 端点（routers/script_writing.py）与 AI 对话 agent（conversation_tools/writing.py）
共用本模块，保证两种入口写出同一格式的剧本题、过同一套剧本质量门。

本模块不感知 HTTP / agent 层异常类型：参数越界抛 ValueError，由调用方转译。
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator

from sqlalchemy.orm import Session

from app.models.script_outline import ScriptOutline
from app.services.text_model import TextModelConfig, stream_with_system

EPISODE_SYSTEM_PROMPT = (
    "你是短剧剧本写手。按给定的本集梗概写一集剧本正文，格式必须严格遵循：\n"
    "1. 场次行：「场 N · 地点 · 时段 · 内/外」\n"
    "2. 动作节拍行：以「△」开头，一句画面动作\n"
    "3. 台词行：「角色名（语气）：台词」，单句不超过 35 字\n"
    "4. 动作与台词交替（节拍流），每场至少一个△动作节拍\n"
    "5. 开场 3 个节拍内必须落下第一句台词（钩子要冷开场）\n"
    "6. 只输出剧本正文，不要解释、不要 markdown。"
)


def load_script_outline(db: Session, story_id: int) -> dict | None:
    """读剧本五件套大纲。缺失 / JSON 损坏 / 非对象一律返回 None。"""
    row = db.query(ScriptOutline).filter(ScriptOutline.story_id == story_id).first()
    if row is None:
        return None
    try:
        outline = json.loads(row.outline)
    except json.JSONDecodeError:
        return None
    return outline if isinstance(outline, dict) else None


def episode_minutes(outline: dict) -> int:
    params = outline.get("params") or {}
    return int(params.get("minutesPerEpisode") or 3)


def build_episode_prompt(
    outline: dict,
    ep: int,
    instruction: str = "",
    anchors: str = "",
) -> tuple[str, str]:
    """按五件套大纲构造第 ep 集的 (system_prompt, user_prompt)。

    anchors：记忆锚点（图谱角色规范名/未收伏笔/前情结尾等），非空时注入，
    防止短剧后集忘记前情——与小说写作的写前锚点同源。
    """
    episodes = outline.get("episodes") or []
    if ep < 1 or ep > len(episodes):
        raise ValueError(f"集数越界：共 {len(episodes)} 集")
    ep_data = episodes[ep - 1]

    minutes = episode_minutes(outline)
    # 时长配比目标：台词 4.5 字/秒 + △动作节拍 2.5 秒/拍，写进初稿防时长偏差
    dialogue_target = int(minutes * 60 * 4.5 * 0.6)
    action_target = max(8, minutes * 10)
    beats_here = [b for b in (outline.get("beats") or []) if int(b.get("episode") or 0) == ep]
    characters = outline.get("characters") or []
    scenes = outline.get("scenes") or []
    scene_names = {s["id"]: s.get("name", "") for s in scenes}

    char_lines = "、".join(
        f"{c.get('name')}（{c.get('role', '')}）"
        for c in characters if c.get("tier") in ("lead", "support")
    )
    beat_lines = "；".join(
        f"第{b.get('episode')}集[{b.get('type')}] {b.get('setup')} → {b.get('payoff')}"
        for b in beats_here
    ) or "本集无登记爽点"
    scene_ids = ep_data.get("sceneIds") or []
    scene_text = "、".join(scene_names.get(sid, sid) for sid in scene_ids)

    user_prompt = (
        f"剧名：{outline.get('source', '')}\n"
        f"本集：第 {ep} 集（全剧 {len(episodes)} 集，单集 {minutes} 分钟预算）\n"
        f"梗概：{ep_data.get('synopsis', '')}\n"
        f"钩子：{ep_data.get('hook', '')}\n"
        f"悬念：{ep_data.get('suspense', '')}\n"
        f"本集爽点：{beat_lines}\n"
        f"可用场景：{scene_text}\n"
        f"出场角色：{char_lines}\n"
        f"时长预算（硬要求）：总时长必须落在 {minutes} 分钟 ±15% 内。\n"
        f"折算公式：台词 4.5 字/秒，每个△动作节拍 2.5 秒。\n"
        f"建议配比：对白总量约 {dialogue_target} 字 + △动作节拍约 {action_target} 个（约 {minutes} 分钟）。\n"
        + (f"记忆锚点（必须遵守，防前后矛盾）：\n{anchors}\n" if anchors else "")
        + f"写作要求：{instruction or '节奏紧，钩子压前3拍，结尾留悬念'}"
    )
    return EPISODE_SYSTEM_PROMPT, user_prompt


async def stream_script_episode(
    cfg: TextModelConfig,
    outline: dict,
    ep: int,
    instruction: str = "",
    anchors: str = "",
) -> AsyncIterator[str]:
    """流式生成第 ep 集剧本正文（节拍流格式），逐段产出增量文本。

    端点可 async for 包装成 SSE；agent 工具可 async for 累加并转发进度。
    anchors：记忆锚点，非空时注入 prompt（防后集失忆）。
    """
    system_prompt, user_prompt = build_episode_prompt(outline, ep, instruction, anchors=anchors)
    async for delta in stream_with_system(
        messages=[{"role": "user", "content": user_prompt}],
        cfg=cfg,
        system_prompt=system_prompt,
        max_tokens=6000,
        disable_reasoning=True,
    ):
        yield delta


def _gate_failures(report: dict) -> list[dict]:
    return [g for g in (report.get("gates") or []) if not g.get("ok")]


def _repair_hint(g: dict, minutes: int) -> str:
    """把违规项翻译成模型能执行的修复指令（时长类给量化配比）。"""
    name = str(g.get("name") or "")
    if name.startswith("时长"):
        dialogue_target = int(minutes * 60 * 4.5 * 0.6)
        action_target = max(8, minutes * 10)
        return (
            f"{name}：{g.get('detail') or '不满足'}。总时长必须落在 {minutes} 分钟 ±15% 内"
            f"（台词 4.5 字/秒 + △动作节拍 2.5 秒/拍）：对白总量约 {dialogue_target} 字"
            f" + △动作节拍约 {action_target} 个，单句不超过 35 字。"
        )
    if name.startswith("开场"):
        return f"{name}：{g.get('detail') or '不满足'}。开场前 3 个节拍内必须落下第一句台词。"
    return f"{name}：{g.get('detail') or '不满足'}"


async def generate_episode_with_quality(
    cfg: TextModelConfig,
    outline: dict,
    ep: int,
    instruction: str = "",
    on_delta=None,
    anchors: str = "",
) -> tuple[str, dict, bool]:
    """生成一集剧本并过剧本质量门；未过时定向修复重试一次。

    与小说引擎同款策略：修订稿的失败项必须比初稿少才采用，避免越修越坏。
    on_delta：可选同步回调，每收到增量文本调用一次（SSE/agent 进度通道用）。
    anchors：记忆锚点（防后集失忆），初稿与修订稿都会带上。
    返回 (最终正文, 质量报告, 是否采用了修订稿)。
    """
    from app.services import script_quality

    async def collect(extra: str) -> str:
        acc = ""
        async for delta in stream_script_episode(cfg, outline, ep, extra, anchors=anchors):
            acc += delta
            if on_delta is not None:
                on_delta(delta)
        return acc

    body = (await collect(instruction)).strip()
    minutes = episode_minutes(outline)
    report = script_quality.validate_episode_text(body, minutes_per_episode=minutes)

    fails = _gate_failures(report)
    if not fails or len(body) < 60:
        return body, report, False

    detail = "；".join(_repair_hint(g, minutes) for g in fails)
    fix_note = f"上一稿质量门未过：{detail}。只修复这些问题重写本集，其余保持不变"
    revised = (await collect(f"{instruction}（{fix_note}）" if instruction else fix_note)).strip()
    report2 = script_quality.validate_episode_text(revised, minutes_per_episode=minutes)
    if len(revised) >= 60 and len(_gate_failures(report2)) < len(fails):
        return revised, report2, True
    return body, report, False
