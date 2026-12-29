"""剧本写作引擎：骨架五件套 → 逐集剧本题（节拍流格式）。

REST 端点（routers/script_writing.py）与 AI 对话 agent（conversation_tools/writing.py）
共用本模块，保证两种入口写出同一格式的剧本题、过同一套剧本质量门。

本模块不感知 HTTP / agent 层异常类型：参数越界抛 ValueError，由调用方转译。
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator

from sqlalchemy.orm import Session

from app.models.script_outline import ScriptOutline
from app.services.text_model import TextModelConfig, complete_chat, stream_with_system
from app.services.script_quality import DURATION_PARAMS, duration_targets

EPISODE_SYSTEM_PROMPT = (
    "你是短剧剧本写手。按给定的本集梗概写一集剧本正文，格式必须严格遵循：\n"
    "1. 场次行：「场 N · 地点 · 时段 · 内/外」，整集从「场 1」开始连续编号\n"
    "2. 动作节拍行：以「△」开头，一句画面动作\n"
    "3. 台词行：「角色名（语气）：台词」，单句不超过 35 字\n"
    "4. 动作与台词交替（节拍流），每场至少一个△动作节拍\n"
    "5. 第一行必须是「场 1 · …」（不得跳过直接写「场 2」），第二行立刻写角色台词冷开场，然后才接△动作，不先连写环境动作\n"
    "6. 只输出剧本正文，不要解释、不要 markdown。"
)


def script_text_to_html(content: str) -> str:
    """剧本正文按行保存为段落：场次 / △动作 / 台词各自一拍。

    小说用 ``_content_to_html`` 的「空行分段」规则；直接套到剧本会把整场
    动作和对白挤进一个 ``<p>``，编辑器和导出都失去节拍感。
    """
    import html as _html

    lines = [line.strip() for line in (content or "").splitlines() if line.strip()]
    return "".join(f"<p>{_html.escape(line)}</p>" for line in lines) or "<p></p>"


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


def _speakers(outline: dict) -> set[str]:
    from app.services.script_quality import speaker_aliases

    aliases: set[str] = set()
    for c in outline.get("characters") or []:
        if c.get("name"):
            aliases |= speaker_aliases(str(c["name"]))
    return aliases


def episode_handoff(previous: str, outline: dict) -> str:
    if not previous:
        return ""
    from app.services.continuity import state_evidence

    from app.services.script_quality import _is_extra_or_role, _speaker_label

    items = state_evidence(previous, sorted(_speakers(outline)))["items"]
    evidence = "；".join(f"{it['holder']}持有/位置：{it['quote']}" for it in items if it.get("holder"))
    # 收集上集已出场的具名配角（不在主角色卡里的，如「林慧兰」「周玉芬」），锁定下集不得换名
    known = _speakers(outline)
    prev_cast: list[str] = []
    for ln in previous.splitlines():
        s = ln.strip()
        if not s or s.startswith(("△", "场")):
            continue
        lbl = _speaker_label(s).removeprefix("内").strip()
        if lbl and lbl not in known and not _is_extra_or_role(lbl) and 2 <= len(lbl) <= 4 and lbl not in prev_cast:
            prev_cast.append(lbl)
    cast_line = "、".join(prev_cast[:12])
    # 抽取上集最后两句台词作为「最后一句话头」，防止下集答非所问或重演问句
    lines = [ln.strip() for ln in previous.splitlines() if ln.strip() and not ln.strip().startswith("场")]
    dialogue_lines = [ln for ln in lines if re.search(r"[：:]", ln) and not ln.startswith("△")]
    last_spoken = dialogue_lines[-2:] if dialogue_lines else lines[-2:]
    spoken_txt = "\n".join(last_spoken)[:400]
    parts = [
        "【跨集交接硬约束】",
        "1. 本集开场紧接上集最后一个动作/话头，不要换时间跳到几小时后，也不要把上集已经挑明的疑问原样再问一遍。",
        "2. 道具位置必须连续：上集已收进衣兜/手包/工具箱的物件，本集要用必须先写出拿出/取出动作；上集交给别人的东西本集不得凭空回到主角手里。",
        "3. 知情一致：上集已经明确回答过/知道的事，角色本集不得再表现成初次听说；刚得知的秘密才可以让角色追问。",
    ]
    if cast_line:
        parts.append(
            "4. 人物姓名锁定：上集已出场的具名配角（" + cast_line + "）本集若再登场，必须原样沿用该姓名，"
            "禁止换成另一个名字或姓氏（例如上集叫林慧兰，本集就不能写成周玉芬）。"
        )
    if evidence:
        parts.append("上集物件最后状态原句（优先以此为准）：" + evidence[:400])
    if spoken_txt:
        parts.append("上集结尾最后两句台词（本集开场须回应或承接）：\n" + spoken_txt)
    parts.append("上集收尾原文：\n" + previous[-900:])
    return "\n".join(parts)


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
    dialogue_target, action_target = duration_targets(minutes * 60)
    beats_here = [b for b in (outline.get("beats") or []) if int(b.get("episode") or 0) == ep]
    characters = outline.get("characters") or []
    scenes = outline.get("scenes") or []
    scene_names = {s["id"]: s.get("name", "") for s in scenes}

    character_ids = set(ep_data.get("characterIds") or [])
    char_lines = "、".join(
        f"{c.get('name')}（{c.get('role', '')}）"
        for c in characters
        if c.get("id") in character_ids
        or (not character_ids and c.get("tier") in ("lead", "support"))
    )
    beat_lines = "；".join(
        f"第{b.get('episode')}集[{b.get('type')}] {b.get('setup')} → {b.get('payoff')}"
        for b in beats_here
    ) or "本集无登记爽点"
    scene_ids = ep_data.get("sceneIds") or []
    scene_text = "、".join(scene_names.get(sid, sid) for sid in scene_ids)

    params = outline.get("params") or {}
    user_prompt = (
        f"剧名：{outline.get('source', '')}\n"
        f"本集：第 {ep} 集（全剧 {len(episodes)} 集，单集 {minutes} 分钟预算）\n"
        f"梗概：{ep_data.get('synopsis', '')}\n"
        f"钩子：{ep_data.get('hook', '')}\n"
        f"悬念：{ep_data.get('suspense', '')}\n"
        f"本集爽点：{beat_lines}\n"
        f"可用场景：{scene_text}\n"
        f"出场角色：{char_lines}\n"
        f"平台：{params.get('platform', '')}，视角：{params.get('viewpoint', '')}，读者：{params.get('audience', '')}。\n"
        "严格锁定人物姓氏与称呼：以上角色卡给出的名字（含括号内本名）是唯一标准，"
        "同一角色禁止在剧本中换姓改名（例如卡叫苏念/顾明轩，就绝不能写成苏念/陆景琛或顾家/周家混用）；"
        "台词署名也用角色卡本名或稳定称谓，不要一会儿用本名一会儿换未登记的姓。\n"
        "禁止擅自引入未登记的具名角色。角色位置、动作和场景头须相符。"
        "接续前集最后的持物人和知情范围，交接和新得知的信息必须演出来，不能重演已完成动作。\n"
        f"时长预算（硬要求）：总时长必须落在 {minutes} 分钟 ±15% 内。\n"
        f"折算公式：台词 {DURATION_PARAMS['chars_per_second']} 字/秒，"
        f"每个△动作节拍 {DURATION_PARAMS['action_seconds']} 秒。\n"
        f"建议配比：对白总量约 {dialogue_target} 字 + △动作节拍约 {action_target} 个（约 {minutes} 分钟）。\n"
        f"对白字数只算冒号后的台词，不含角色名和动作说明；{action_target} 组动作与对白应展开"
        "现有冲突中的试探、受阻、反击与代价，不能反复复述同一信息或提前写下一集。\n"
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
    minutes = episode_minutes(outline)
    part_count = 3 if minutes >= 2 else 2
    messages = [{"role": "user", "content": user_prompt}]
    from app.services.script_quality import SCENE_RE

    scene = 0

    def renumber(line: str) -> str:
        nonlocal scene
        match = SCENE_RE.match(line.lstrip())
        if not match:
            return line
        scene += 1
        pad = len(line) - len(line.lstrip())
        return line[:pad + match.start(1)] + str(scene) + line[pad + match.end(1):]

    from app.services.script_quality import polish_episode_beats

    def clean_line(line: str) -> str:
        stripped = line.strip().replace("**", "")
        if not stripped or stripped.startswith("```"):
            return ""
        # 场次行交给全局 renumber 保证从场 1 连续；其余行走超长切分/格式兜底。
        if SCENE_RE.match(stripped):
            return renumber(stripped)
        return polish_episode_beats(stripped)

    parts: list[str] = []
    for index in range(part_count):
        seconds = _draft_episode_seconds("\n".join(parts), minutes)
        final = index == part_count - 1
        remaining_middle = part_count - index - 1
        # 中段在完整节拍处交接，给完整生成的集末落点保留时间；不截断结尾。
        part_seconds = max(5, round(minutes * 60 - seconds) if final else
                           round((minutes * 60 * 0.86 - seconds) / remaining_middle))
        dialogue, actions = duration_targets(part_seconds)
        line_target = max(1, round(dialogue / actions))
        messages.append({"role": "user", "content": (
            f"【连续剧本 {index + 1}/{part_count}】程序已估时 {seconds} 秒；"
            f"这次只新增约 {part_seconds} 秒，对白约 {dialogue} 字，△动作约 {actions} 个。"
            + ("现在只完成尚未完成的本集落点和集末悬念，不重新调查、不再追加新场景。" if final else
               "继续本集尚未展开的冲突和证据攻防，集末悬念留给最后一部分。")
            + "不得复述已有节拍，不写下一集；只输出新增的场次、动作和台词，场次编号接续。"
        )})
        accepted: list[str] = []
        pending = ""
        handed_off = False
        part_system = system_prompt + (
            f"\n本次片段共约 {actions} 组节拍：每组一行△动作、一行角色台词，"
            f"每行台词约 {line_target} 字（不含角色名），不超过35字。"
            "不要把动作概括成大段，不要省略整组；每组推进一次试探、受阻、证据或回应，不重复传递同一消息。"
            "第一组可以先台词后动作，以满足冷开场。只写本次片段，整集由程序拼接。"
        )
        if parts:
            yield "\n"
        async for delta in stream_with_system(
            messages=messages, cfg=cfg, system_prompt=part_system,
            timeout=300, first_token_timeout=180, max_tokens=max(1600, part_seconds * 30),
            disable_reasoning=True,
        ):
            if handed_off:
                continue  # Drain for provider usage; unused candidates never become manuscript facts.
            pending += delta
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                cleaned = clean_line(line)
                if not cleaned:
                    continue
                piece = cleaned + "\n"
                accepted.append(piece)
                yield piece
                if (not final and _draft_episode_seconds("".join(accepted), minutes) >= part_seconds
                        and not cleaned.startswith("场")):
                    handed_off = True
                    pending = ""
                    break
        if pending and not handed_off:
            cleaned = clean_line(pending)
            if cleaned:
                accepted.append(cleaned)
                yield cleaned
        part = "".join(accepted).strip()
        if not part:
            from app.exceptions import UpstreamError

            raise UpstreamError("短剧分段生成返回空内容，未提交不完整剧本")
        parts.append(part)
        # assistant 历史里场次编号重排为片段内 1..k，避免模型下段接着上一段场号或跳号。
        seg_scene = 0
        hist_lines = []
        for l in part.splitlines():
            m = SCENE_RE.match(l.strip())
            if m:
                seg_scene += 1
                l = SCENE_RE.sub(f"场 {seg_scene}", l.strip(), count=1)
            hist_lines.append(l)
        messages.append({"role": "assistant", "content": "\n".join(hist_lines)})


def _draft_episode_seconds(text: str, minutes: int) -> float:
    """未署名对白也预留时间；正式验收仍要求补齐说话人，不能悄悄当零秒。"""
    from app.services.script_quality import validate_episode_text

    report = validate_episode_text(text, minutes)
    tentative = sum(
        len(re.sub(r"\s+", "", line).strip('“”"')) / DURATION_PARAMS["chars_per_second"]
        for line in report["unparsed_lines"] if line.startswith(('“', '"'))
    )
    return report["seconds"] + tentative


def _gate_failures(report: dict) -> list[dict]:
    return [g for g in (report.get("gates") or []) if not g.get("ok")]


def _repair_hint(g: dict, minutes: int) -> str:
    """把违规项翻译成模型能执行的修复指令（时长类给量化配比）。"""
    name = str(g.get("name") or "")
    if name.startswith("时长"):
        dialogue_target, action_target = duration_targets(minutes * 60)
        return (
            f"{name}：{g.get('detail') or '不满足'}。总时长必须落在 {minutes} 分钟 ±15% 内"
            f"（台词 4.5 字/秒 + △动作节拍 2.5 秒/拍）：对白总量约 {dialogue_target} 字"
            f" + △动作节拍约 {action_target} 个，单句不超过 35 字。"
        )
    if name.startswith("开场"):
        return f"{name}：{g.get('detail') or '不满足'}。开场前 3 个节拍内必须落下第一句台词。"
    return f"{name}：{g.get('detail') or '不满足'}"


def _gate_key(gate: dict) -> str:
    name = str(gate.get("name") or "")
    return "duration" if name.startswith("时长") else name


def _safe_improvement(before: dict, after: dict) -> bool:
    after_gates = {_gate_key(g): g for g in after.get("gates", [])}
    if any(g.get("ok") and not after_gates.get(_gate_key(g), {}).get("ok")
           for g in before.get("gates", [])):
        return False
    before_failures = len(_gate_failures(before))
    after_failures = len(_gate_failures(after))
    return after_failures < before_failures or (
        after_failures == before_failures
        and abs(after.get("seconds", 0) - after["budget"])
        < abs(before.get("seconds", 0) - before["budget"])
    )


async def _patch_episode_content(cfg, old_body: str, detail: str, *, minutes: int,
                                 anchors: str = "", instruction: str = "", speakers: set[str] | None = None) -> tuple[str, dict]:
    """自动修复只改登记节拍；原场次顺序和集末两拍受到保护。"""
    from app.services.chapter_writer import apply_chapter_patch
    from app.services.chapter_quality_controller import paragraph_preservation
    from app.services.script_quality import validate_episode_text

    lines = [line.strip() for line in old_body.splitlines() if line.strip()]
    before = validate_episode_text(old_body, minutes, speakers=speakers)
    numbered = "\n".join(
        f"[P{i}]（{validate_episode_text(line, minutes)['seconds']}秒）{line}"
        for i, line in enumerate(lines, 1)
    )
    delta_seconds = before["seconds"] - minutes * 60
    adjustment = f"净减少约 {delta_seconds:.1f} 秒" if delta_seconds > 0 else f"净增加约 {-delta_seconds:.1f} 秒"
    raw = await complete_chat([
        {"role": "system", "content": (
            EPISODE_SYSTEM_PROMPT
            + '\n本次只输出 JSON 补丁：{"replace":[{"id":3,"text":"新的节拍行"}],"delete":[5],'
            '"insert_after":[{"id":4,"text":"新增节拍行"}]}。编号来自[P编号]，不要输出整集。'
            "只修失败项，压缩重复传递的消息、重复动作和空转对白；保留关键证据与选择的因果。"
            "偏短时补本集既有冲突中的缺拍，不重复线索、不引入下一集事件。"
            "不得删改最后两个节拍，未修改的节拍保持原样。"
        )},
        {"role": "user", "content": (
            f"当前估时 {before['seconds']} 秒，目标 {minutes * 60} 秒，"
            f"请{adjustment}。\n"
            f"只修复：{detail}\n写作要求：{instruction}\n连续性依据：{anchors}\n"
            f"受保护的结尾编号：{max(1, len(lines) - 1)}、{len(lines)}\n{numbered}"
        )}], cfg, timeout=300, max_tokens=4000, disable_reasoning=True)
    patch = apply_chapter_patch("\n".join(lines), raw)
    candidate = "\n".join(line.strip() for line in patch.text.splitlines() if line.strip())
    preserved = paragraph_preservation(old_body, candidate)
    after = validate_episode_text(candidate, minutes, speakers=speakers)
    reason = (
        patch.error or ("ending-changed" if not candidate.endswith("\n".join(lines[-2:])) else "")
        or ("too-much-change" if preserved < 0.55 else "")
        or ("no-safe-improvement" if not _safe_improvement(before, after) else "")
    )
    diagnostics = {"accepted": not reason, "reason": reason, "preserved": preserved,
                   "candidate_seconds": after["seconds"], "original_seconds": before["seconds"]}
    if reason:
        return old_body, {**before, "repair": diagnostics}
    return candidate, {**after, "repair": diagnostics}


async def revise_episode_with_quality(
    cfg: TextModelConfig,
    outline: dict,
    ep: int,
    old_body: str,
    feedback: str,
    *,
    anchors: str = "",
    style_layer: str = "",
) -> tuple[str, dict, bool]:
    """按作者意见增量修订一集，并重新过剧本格式/时长质量门。

    剧本不能复用小说修订器：小说的空行分段和散文提示词会破坏场次/△动作/台词格式。
    这里保留原剧情节拍，只按作者意见改，并返回复检后的真实报告。
    """
    from app.services import script_quality

    minutes = episode_minutes(outline)
    _, outline_prompt = build_episode_prompt(outline, ep, "", anchors=anchors)
    style_block = (
        f"\n\n【作者最后选中的文风模板（修订时继续遵守）】\n{style_layer.strip()}"
        if (style_layer or "").strip() else ""
    )
    raw = await complete_chat(
        [
            {
                "role": "system",
                "content": (
                    EPISODE_SYSTEM_PROMPT
                    + "\n你正在做增量修订：保留原稿剧情顺序、场次功能和集末悬念，"
                    "只落实作者意见；输出完整修订后的本集剧本正文。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{outline_prompt}\n\n"
                    f"【作者修订意见】\n{feedback[:2000]}\n"
                    f"{style_block}\n\n"
                    f"【上一稿剧本】\n{old_body}"
                ),
            },
        ],
        cfg,
        timeout=300,
        max_tokens=6000,
        disable_reasoning=True,
    )
    revised = (raw or "").strip()
    if revised.startswith("```"):
        lines = revised.splitlines()[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        revised = "\n".join(lines).strip()
    old_report = script_quality.validate_episode_text(old_body, minutes_per_episode=minutes, speakers=_speakers(outline))
    if len(revised) < 60:
        return old_body, old_report, False
    revised = script_quality.polish_episode_beats(revised)
    new_report = script_quality.validate_episode_text(revised, minutes_per_episode=minutes, speakers=_speakers(outline))
    # A requested edit may leave the score unchanged, but cannot lose a passing gate.
    old_passed = {_gate_key(g) for g in old_report["gates"] if g["ok"]}
    new_passed = {_gate_key(g) for g in new_report["gates"] if g["ok"]}
    if old_passed <= new_passed:
        return revised, new_report, True
    return old_body, old_report, False


async def _append_episode_content(
    cfg: TextModelConfig,
    outline: dict,
    ep: int,
    old_body: str,
    *,
    anchors: str,
    minutes: int,
    report: dict,
) -> tuple[str, dict]:
    """短集只补中间节拍，原有场次与最后的钩子保持不动。"""
    from app.services import script_quality

    _, outline_prompt = build_episode_prompt(outline, ep, "", anchors=anchors)
    current_seconds = float(report.get("seconds") or 0)
    target_seconds = minutes * 60
    missing_seconds = max(0, target_seconds - current_seconds)
    if missing_seconds <= 0:
        return old_body, report
    dialogue_target, action_target = duration_targets(missing_seconds)
    raw = await complete_chat(
        [
            {
                "role": "system",
                "content": (
                    EPISODE_SYSTEM_PROMPT
                    + "\n你只补写缺失节拍，不重写原稿。只输出要插入的场次/△动作/台词，"
                    "不要复述已有内容，不要输出完整剧本。"
                    f"本次需要 {action_target} 组节拍，每组一行△动作和一行对白，"
                    f"每行对白约 {max(1, round(dialogue_target / action_target))} 字，不含角色名。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{outline_prompt}\n\n"
                    f"上一稿时长 {current_seconds:.2f} 秒，目标 {minutes} 分钟。"
                    f"请补约 {missing_seconds} 秒：对白约 {dialogue_target} 字，"
                    f"△动作约 {action_target} 个。\n\n"
                    "补充内容会插在最后两个节拍之前，请保持集末悬念仍在最后。\n\n"
                    f"【上一稿】\n{old_body}"
                ),
            },
        ],
        cfg,
        timeout=300,
        max_tokens=4000,
        disable_reasoning=True,
    )
    insertion = (raw or "").strip()
    if insertion.startswith("```"):
        parts = insertion.splitlines()[1:]
        if parts and parts[-1].strip().startswith("```"):
            parts = parts[:-1]
        insertion = "\n".join(parts).strip()
    if len(insertion) < 40:
        return old_body, report
    lines = [line for line in old_body.splitlines() if line.strip()]
    if len(lines) >= 2:
        expanded = "\n".join(lines[:-2] + insertion.splitlines() + lines[-2:])
    else:
        expanded = old_body + "\n" + insertion
    expanded = script_quality.polish_episode_beats(expanded)
    new_report = script_quality.validate_episode_text(expanded, minutes_per_episode=minutes, speakers=_speakers(outline))
    if _safe_improvement(report, new_report):
        return expanded, new_report
    return old_body, report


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

    body = script_quality.polish_episode_beats((await collect(instruction)).strip())
    minutes = episode_minutes(outline)
    report = script_quality.validate_episode_text(body, minutes_per_episode=minutes, speakers=_speakers(outline))

    fails = _gate_failures(report)
    if not fails or len(body) < 60:
        return body, report, False

    detail = "；".join(_repair_hint(g, minutes) for g in fails)
    if (report["seconds"] < report["budget"]
            and all(str(gate.get("name") or "").startswith("时长") for gate in fails)):
        expanded, report_expanded = await _append_episode_content(
            cfg,
            outline,
            ep,
            body,
            anchors=anchors,
            minutes=minutes,
            report=report,
        )
        if expanded.strip() != body:
            return expanded.strip(), report_expanded, True
        return body, report, False

    revised, report2 = await _patch_episode_content(
        cfg, body, detail, minutes=minutes, anchors=anchors, instruction=instruction, speakers=_speakers(outline),
    )
    if len(revised) >= 60 and _safe_improvement(report, report2):
        return revised, report2, True
    return body, report, False
