"""创作材料生成：一句话建书时，按 novel-writer 规范生成角色DNA档案与情绪节拍表。

对应参考项目 output/创作材料/ 下的两类文件：
- 角色DNA档案（dna）：每个角色可推导行为的档案；
- 情绪节拍表（beats）：卷级 + 每5章一段的情绪曲线表 + 感官锚点。

产物存入 craft_docs（kind=dna / beats），写章时由 _build_craft_anchor 注入。
生成失败不阻断建书（返回空串，后续以已落库材料为准）。
"""
from __future__ import annotations

from app.core.logging import get_logger

logger = get_logger("services.craft_material_generator")

# 单份材料的最长等待：正常 4k token 约 2 分钟，超过就放弃（材料可降级）。
_MATERIAL_TIMEOUT_S = 180

_DNA_SYSTEM = """你是资深网文策划。基于故事圣经与大纲，为这部作品撰写「角色DNA档案」。

要求（novel-writer 规范）：
- 覆盖主角 + 2-3 名关键配角（大纲前几章会出场的；后续才登场的大反派只写身份一句，不展开）
- 每个角色包含：年龄与身份、过去事件（1-2个具体事件）、核心恐惧、内心渴望、
  行为驱动（恐惧与渴望如何驱动行为）、说话节奏、固定感知（紧张/饿/疼时的身体反应）、
  标志动作变体（放松/紧绷/失控三种）、角色弧线、与其他主要人物关系
- 反派额外写：轻蔑台词习惯
- 主角的恐惧与渴望必须能从过去事件推导出来（不能凭空）
- 指定 1-2 名有名有姓的情绪代理人：反馈功能（震惊传播/迪化认可/后悔等）+ 激动时的口头禅或动作

输出 Markdown，格式：
## 主角：名字
- 年龄与身份：…
- 过去事件：…
- 核心恐惧：…
- 内心渴望：…
- 行为驱动：…
- 说话节奏：…
- 固定感知：…
- 标志动作变体：…
- 角色弧线：…
- 与主要人物：…

## 配角：名字
…（同主角格式；反派额外加「轻蔑台词习惯」）

## 情绪代理人
- 名字：反馈功能…；习惯…"""

_BEATS_SYSTEM = """你是资深网文策划。基于故事圣经与大纲，为这部作品撰写「第一卷情绪节拍表」。

要求（novel-writer 规范）：
- 先写卷级节拍：卷目标、主要对手、冲突类型、主角代价、卷末高潮、下一卷入口
- 再按每 5 章一段做节拍表（表格列：章节段、起始强度、结束强度、主情绪、价值转折、代价与信息变化；
  强度 1-10；商业网文锯齿上行，首段强度不低于 7）
- 之后列出「必须保留的感官锚点」：3-5 条可复用的固定感官意象（气味/身体反应/环境声），
  供每章写作复用，不临时发明
- 最后按章写「## 第N章《章名》」小节：核心事件（一句话）+ 章末钩子（具体事件，
  类型在悬念揭示/危机逼近/选择两难/身份反转/目标升级/情绪决裂之间轮换）

输出 Markdown，格式：
## 第一卷
- 卷目标：…
- 主要对手：…
- 冲突类型：…
- 主角代价：…
- 卷末高潮：…
- 下一卷入口：…

### 节拍表
| 章节段 | 起始强度 | 结束强度 | 主情绪 | 价值转折 | 代价与信息变化 |
|---|---|---|---|---|---|
| 1-5 | 7 | 8 | … | … | … |

### 必须保留的感官锚点
- …

## 第1章《章名》
- 核心事件：…
- 章末钩子：…"""


def _outline_text(outline: list[dict]) -> str:
    """大纲 → 紧凑文本（章名+定位），供材料生成参考。"""
    lines: list[str] = []
    idx = 0
    for vol in outline or []:
        title = str(vol.get("volume") or "").strip()
        if title:
            lines.append(f"卷：{title}")
        for ch in vol.get("chapters", []) or []:
            idx += 1
            name = str(ch.get("name") or "").strip() or f"第{idx}章"
            pos = str(ch.get("summary") or "").strip()
            lines.append(f"第{idx}章《{name}》{('（' + pos + '）') if pos else ''}")
    return "\n".join(lines)


async def generate_craft_materials(
    cfg,
    *,
    title: str,
    bible: dict,
    outline: list[dict],
    on_progress=None,
    errors: list[str] | None = None,
) -> dict:
    """生成创作材料（dna/beats Markdown）。失败返回空 dict，不阻断建书。

    DNA 与节拍表互不依赖，**并发生成**：等待时间≈单次调用（省一半）。
    on_progress(done_count, label)：每完成一份材料回调一次（SSE 真实进度用）。
    errors：可选列表，传入时追加单项失败/超时/过短原因，便于任务态如实提示。
    """
    import asyncio

    from app.services.text_model import (
        LONG_FORM_MAX_TOKENS,
        complete_chat,
        reasoning_extra_for_effort,
        reasoning_headroom,
    )

    bible_text = str(bible)[:3000]
    outline_text = _outline_text(outline)
    base = f"书名：《{title}》\n\n故事圣经：\n{bible_text}\n\n大纲：\n{outline_text}"
    extra_body = reasoning_extra_for_effort(cfg, "low")
    call_kwargs = {"extra_body": extra_body} if extra_body else {}
    max_tokens = (
        min(LONG_FORM_MAX_TOKENS, 4096 + reasoning_headroom("low"))
        if extra_body
        else LONG_FORM_MAX_TOKENS
    )

    done_count = 0

    async def _gen(system: str, label: str) -> str:
        nonlocal done_count
        try:
            # 非流式调用没有首字保护：上游偶发挂住时，单份材料能卡满 10 分钟，
            # 建书任务一直停在 40%。材料可降级，超时直接放弃，别拖住建书。
            raw = await asyncio.wait_for(
                complete_chat(
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": base},
                    ],
                    cfg,
                    timeout=600,
                    max_tokens=max_tokens,
                    **call_kwargs,
                ),
                timeout=_MATERIAL_TIMEOUT_S,
            )
            done_count += 1
            if on_progress:
                on_progress(done_count, label)
            text = (raw or "").strip()
            if len(text) <= 100 and errors is not None:
                errors.append(f"{label}生成内容过短（{len(text)} 字），已跳过")
            return text
        except TimeoutError:
            msg = f"{label}生成超时（超过 {_MATERIAL_TIMEOUT_S} 秒）"
            logger.warning(msg)
            if errors is not None:
                errors.append(msg)
            return ""
        except Exception as exc:
            msg = f"{label}生成失败：{exc}"
            logger.warning(msg)
            if errors is not None:
                errors.append(msg)
            return ""

    dna, beats = await asyncio.gather(
        _gen(_DNA_SYSTEM, "角色DNA"),
        _gen(_BEATS_SYSTEM, "情绪节拍表"),
    )
    materials: dict = {}
    if len(dna) > 100:
        materials["dna"] = dna
    if len(beats) > 100:
        materials["beats"] = beats
    return materials


def build_confirmation_doc(*, title: str, bible: dict, word_count: int) -> str:
    """从圣经零成本拼出「故事规划确认表」（后续以已落库材料为准）。"""
    p = bible.get("protagonist") or {}
    return "\n".join(
        f"- {k}：{v}"
        for k, v in (
            ("书名", title),
            ("平台/赛道", bible.get("platform") or "未指定"),
            ("主线冲突", bible.get("core_conflict") or "未指定"),
            ("主角", p.get("name") or "未指定"),
            ("每章目标字数", f"{word_count} 字" if word_count else "未指定"),
        )
        if v
    )
