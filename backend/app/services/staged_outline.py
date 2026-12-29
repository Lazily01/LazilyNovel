"""分阶段建书规划服务（对标书童分步架构，保持既有 bible/outline 落库契约不变）。

四步流水线：
1. premise   定调与前提：先锁赛道/阅读语气（禁止商业或日常题材默认滑向纯文学散文腔），明确现实利害差距与金手指首秀回报；
2. characters 核心人物卡：严控首批人数（短篇 2~4 人，中长篇首批 3~5 人），锁定每位配角的首次登场章 intro_chapter；
3. rules     世界硬规则 + 伏笔 + 语义矛盾自检（对照修复 full_story / foreshadowing / forbidden 与常识漏洞）；
4. outline   首批章纲：前 3 章死扣核心冲突与金手指/前提兑现，按 intro_chapter 控出场，禁止跨章重演已完成动作。

返回 (plan_data, report)：plan_data 可直接喂给 story_bootstrap.create_story_from_outline()。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import get_logger
from app.exceptions import UpstreamError
from app.services.chapter_v2_pipeline import _complete_with_bounded_thinking
from app.services.text_model import EmptyModelResponse, TextModelConfig, complete_chat
from app.utils.llm_json import LLMJSONParseError, parse_llm_json

logger = get_logger("services.staged_outline")

_LITERARY_TOKENS = ("纯文学", "征文", "散文", "意识流", "文艺片")


def outline_engine_name() -> str:
    return os.getenv("LAZILY_OUTLINE_ENGINE", "legacy").strip().lower()

_STAGE1_PREMISE = """你是资深网文与类型小说总策划。这一步只做【定调与故事前提】，不写人物表和分章大纲。
只输出严格 JSON（无 markdown 代码块或额外解释）：
{
  "title": "书名（4-10字；用户给了书名必须原样沿用）",
  "style_note": "一句话文风（明确：口语对话推进、短段干脆、直白好读、少用装饰比喻）",
  "premise": "100-160字故事前提：主角是谁、具体困境和量化赌注、开篇事件、核心悬念",
  "core_experience": "一句话核心追读期待",
  "golden_finger": "金手指/核心设定：机制、直观呈现、限制、代价（现实题材无金手指则写“无金手指”并写清现实约束）",
  "core_conflict": "主线核心冲突（谁vs谁、具体利益/情感赌注、为什么躲不开）",
  "mainline": {
    "opening": "开局1-3章必须达成的抓手与第一次兑现",
    "midpoint": "中段大转折",
    "ending": "结局方向"
  },
  "value_tracks": [
    {"name": "轨道名（首项为主卖点）", "goal": "长期追求", "signals": ["具体行动短语"], "setbacks": ["具体倒退短语"]}
  ],
  "full_story": "完整故事总览（短篇300-450字，中长篇450-750字）。必须因果自洽，不留前后打架的设定。"
}

铁律：
1. 除非用户需求明确要求“纯文学/征文/散文”，否则一律按【大众好读、强场景、口语对话多、少比喻】定调。
2. 赌注必须具体可感（例如“月薪三千二 vs 手术费五十万”“今晚不接到孩子就会出事”），别写空泛的“证明自己”“找回尊严”。
3. 若有金手指，必须在 opening 里写清“第一次让读者亲眼看见能力生效并带来回报/代价”是什么，不能拖到好几章以后。
4. value_tracks 给 2~3 条即可，别铺太散。
5. 全程用直白、具体的动作和事实表述，不要在大纲/总览里堆砌比喻（别写“地裂如龟壳”“血丝般”“像根发丝”等修辞）。"""

_STAGE2_CHARACTERS = """你是小说人物架构师。基于已锁定的【定调与故事前提】，设计主角和首批核心配角。
只输出严格 JSON（无 markdown 代码块或额外解释）：
{
  "protagonist": {
    "name": "主角名",
    "gender": "男或女（全书统一人称代词，严禁混用他/她或冲突称呼）",
    "personality": "性格与致命弱点（20-40字）",
    "motivation": "具体动机（20-40字）",
    "starting_state": "开篇处境（20-40字）",
    "arc": "成长弧线（起点→终点）",
    "fear": "最怕失去什么",
    "desire": "最想得到什么",
    "drive": "恐惧和渴望如何驱动行动",
    "speech": "说话方式（简短口语特征，少掉书袋）",
    "inner_conflict": "口头立场与真实行动的矛盾",
    "pain_point": "决定底线的旧事或痛点",
    "mannerism": "低频动作参考（非每章必演）",
    "senses": "感知偏好（低频参考）"
  },
  "supporting_cast": [
    {
      "name": "唯一姓名（全书固定，不得改姓或混称）",
      "gender": "男或女（全书统一代词，严禁混用他/她）",
      "role": "身份及与主角的明确关系（只给一种主身份，别既写房东又写保洁）",
      "intro_chapter": 1,
      "function": "在主线中的具体作用",
      "desire": "自己想要什么",
      "fear": "最怕失去什么",
      "drive": "如何推动其行动",
      "speech": "说话腔调（与主角明显区分）",
      "mannerism": "标志性小动作",
      "contempt": "反派轻蔑台词习惯（非反派写“无”）"
    }
  ],
  "emotion_agents": [
    {"name": "必须来自 supporting_cast", "feedback": "提供哪种情绪反馈/读者嘴替", "habit": "反应方式"}
  ]
}

严控人数（非常重要，宁精勿多）：
- 短篇（≤10章）：supporting_cast 严格 2~4 人。
- 中/长篇（>10章）：首批 supporting_cast 严格 3~5 人！只建首批 10~12 章真正出场的核心人物，不要提前塞进 8~10 个未来角色。
- 前 3 章同时登场的配角（intro_chapter <= 3）最多 3~4 人，让读者迅速记住人。
- 姓名不得撞姓（避免“老赵/老王”这种容易写混的路人称呼），每人身份单一清晰。
- 描述角色性格、动作和习惯时用直白事实，少写“像……似的”类比喻，防止污染正文文风。
- 每位角色必须明确填写 gender（男/女），且本卡片与后续大纲、对话称呼（如“小丫头/小子”）和代词（他/她）必须完全一致，禁止中途变性。"""

_STAGE3_RULES_AUDIT = """你是挑剔的小说逻辑与连续性总编。基于【定调与前提】+【核心人物卡】，产出世界硬规则、伏笔和禁泄项，同时**主动揪出并修复上游材料里的自相矛盾与常识漏洞**。
只输出严格 JSON（无 markdown 代码块或额外解释）：
{
  "world_rules": [
    "3-4条真正影响剧情的硬规则（包含常见现实疑问的堵口，例如为何不能直接带另一个孩子一起接、能力使用次数与代价、单次道具不可复原）"
  ],
  "foreshadowing_plan": [
    {
      "seed": "具体物件/反常细节（短篇2-4条闭环，中长篇首批4-6条即可，宁精勿散）",
      "scope": "story|volume|stage",
      "setup_chapter": 1,
      "echo_chapters": [2],
      "payoff": "回收方式",
      "payoff_chapter": 5,
      "owner": "关联角色名（必须在人物卡里）",
      "status": "planned"
    }
  ],
  "forbidden": [
    "1-3条明确禁泄项（与 full_story 的真相口径必须完全一致，不得互相否定）"
  ],
  "repaired_full_story": "如发现 full_story 与伏笔/人物身份/forbidden 有冲突，输出修复后的完整故事总览；无冲突则原样保留",
  "repaired_roles": {
    "角色名": "仅当某配角的 role 存在身份冲突或错位（如主摊主写成老主顾）时填写修正后的单一身份，无冲突则留空对象 {}"
  },
  "audit_notes": [
    "逐条列出你发现并修掉的逻辑矛盾、身份打架或常识漏洞（无则空数组）"
  ]
}

必查 4 件事：
1. 身份与行为自洽：例如主角父亲自己是馄饨摊主，绝不能写“父亲在摊上买馄饨多放一枚铜板”；有唯一身份的配角不得冒出冲突副业，若需修正同步填入 repaired_roles。
2. 真相与禁泄一致：full_story 里写的事件真相必须和 foreshadowing_plan、forbidden 完全一致（绝不能一边写“母亲救落水娃而死”，一边写“母亲是落水娃”）。
3. 堵住最直观的现实替代方案：读者第一反应会问“为什么不直接 XX（例如带着另一个孩子一起去 / 直接报警 / 直接查监控）”，必须在 world_rules 里给出合理阻碍。
4. 伏笔范围合法：setup_chapter <= payoff_chapter，且均在首批章数范围内。伏笔和规则全部用平实事实写法，不要写“像根发丝/像一粒小珠子/地裂如龟壳”等比喻。"""

_STAGE4_OUTLINE = """你是专精连载开篇留存的章纲编辑。基于已通过自检的【前提】【人物卡】【硬规则与伏笔】，编写首批章节大纲。
只输出严格 JSON（无 markdown 代码块或额外解释）：
{
  "outline": [
    {
      "volume": "卷名",
      "goal": "本卷核心目标",
      "opponents": "本卷主要对手或核心阻力",
      "cost": "主角在本卷付出的代价",
      "climax": "本卷爆点",
      "chapters": [
        {
          "name": "章名（3-8字）",
          "summary": "一句干脆的本章具体事件（谁要干什么、遇什么阻力、最后发生什么变化）",
          "cause": "承接上章结果的前因",
          "goal": "本章主角眼前诉求",
          "choice": "关键选择或行动",
          "cost": "代价或风险",
          "effect": "章末已经落地的状态变化（下章只能从这之后推进）",
          "complication": "引出下章的新麻烦"
        }
      ]
    }
  ]
}

硬纪律（专门解决开篇拖沓、乱跳支线、重复演戏）：
1. **前 3 章死扣主线核心冲突**：
   - 第 1 章：直接亮出具体处境与赌注，若有金手指/核心奇遇，本章内必须**亲眼生效一次**（不是靠猜或推理糊弄）。
   - 第 2 章：从第 1 章的结果升级矛盾，出现正面对撞、具体交易或第一笔回报/代价，让主角与核心对手/盟友直接交手。**若第 1 章结尾刚当面爆出震撼原话或重大身世/秘密，第 2 章必须正面追问、求证或采取有后果的行动，严禁退回全章独处翻旧物！**
   - 第 3 章：继续围绕第 1~2 章已经拉开的冲突和悬念推进（交差、露馅、追查或两难抉择），**禁止**在第 3 章突然拐去无关配角/支线（如房东收租）打断主线！
2. **严守人物出场章**：第 N 章只能出现 intro_chapter <= N 的配角，禁止提前点名未登场角色。
3. **禁止跨章重演**：第 N 章必须从第 N-1 章的 effect 之后开场。已经接下的委托、收下的钱、宣布的消息，下章不许再演一遍“接单/收钱/宣布”。
4. **不要提前泄密**：forbidden 指定的禁泄真相在前置章节不得揭破。
5. **数字锚定与去比喻**：核心金额/期限（如手术费 50 万、期限半年）在章纲里写原数，别含糊省略或乱改；所有章纲字段只写动作、状态和结果，不要写“像树枝分杈/像闪电/像刀割”等比喻。
6. **道具归属唯一**：若某角色在本章“取走/拿走/带走/烧毁”某核心物件，同章后段和下一章主角绝不能再把同一件东西“留存/出售/从兜里掏出”，除非明确写清“只取走副本/交回/抢回/另有备份”。
7. **禁止连续独角戏**：前 3 章禁止连续两章全靠主角独自关在屋里翻旧物、查纸张、自言自语；第 2、3 章至少要安排一位已登场角色当面交锋、来访、电话或外部阻力，用对话推进信息。"""


@dataclass
class StagedBuildRequest:
    prompt: str
    genre: str = ""
    audience: str = ""
    length: str = "短篇"
    title: str = ""
    style: str = ""
    platform: str = ""
    viewpoint: str = "第三人称"
    protagonist: str = ""
    opening: str = ""
    golden_finger: str = ""
    reference_work: str = ""
    pack_block: str = ""
    interview_block: str = ""
    profile_block: str = ""
    word_count: int = 2000
    total_chapters: int = 0
    adjust: str = ""


@dataclass
class StagedBuildReport:
    stages: list[str] = field(default_factory=list)
    audit_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    early_cast_count: int = 0
    total_cast_count: int = 0
    chapter_count: int = 0


def _target_initial_chapters(length: str, total_chapters: int) -> int:
    if length == "短篇":
        return max(3, min(total_chapters or 8, 10))
    if 0 < total_chapters <= 10:
        return max(3, total_chapters)
    if total_chapters > 10:
        return min(total_chapters, 12)
    return 12 if length == "长篇" else 10


def _brief_text(req: StagedBuildRequest, init_chapters: int) -> str:
    total_label = req.total_chapters if req.total_chapters > 0 else ("约80-120" if req.length == "长篇" else ("约40-60" if req.length == "中篇" else init_chapters))
    lines = [f"创作需求：{req.prompt.strip()}"]
    if req.title.strip():
        lines.append(f"书名（必须沿用）：{req.title.strip()}")
    if req.genre.strip():
        lines.append(f"题材：{req.genre.strip()}")
    if req.audience.strip():
        lines.append(f"目标读者：{req.audience.strip()}")
    lines.append(f"篇幅形态：{req.length}（全书目标 {total_label} 章，本次首批规划 {init_chapters} 章）")
    lines.append(f"叙事视角：{req.viewpoint or '第三人称'}")
    lines.append(f"每章目标字数：约 {req.word_count or 2000} 字")
    if req.style.strip():
        lines.append(f"作者指定文风：{req.style.strip()}")
    if req.platform.strip():
        lines.append(f"作者指定平台/赛道：{req.platform.strip()}")
    if req.protagonist.strip():
        lines.append(f"主角要求：{req.protagonist.strip()}")
    if req.opening.strip():
        lines.append(f"开篇要求：{req.opening.strip()}")
    if req.golden_finger.strip():
        lines.append(f"金手指要求：{req.golden_finger.strip()}")
    if req.reference_work.strip():
        lines.append(f"参考作品（写法与气质参照，必须遵循）：{req.reference_work.strip()}")
    if req.profile_block.strip():
        lines.append(req.profile_block.strip())
    if req.pack_block.strip():
        lines.append(f"【建书时必须遵守的写作包】\n{req.pack_block.strip()}")
    if req.interview_block.strip():
        lines.append(req.interview_block.strip())
    if req.adjust.strip():
        lines.append(f"补充调整：{req.adjust.strip()}")
    return "\n".join(lines)


def _is_explicit_literary(req: StagedBuildRequest) -> bool:
    combined = f"{req.prompt} {req.genre} {req.style} {req.platform}"
    return any(tok in combined for tok in _LITERARY_TOKENS)


def validate_staged_consistency(
    plan_data: dict[str, Any],
    req: StagedBuildRequest,
    init_chapters: int,
) -> list[str]:
    """零 LLM 硬校验：抓纯文学漂移、前 3 章人数超标、未登场角色偷跑、伏笔越界。"""
    warnings: list[str] = []
    bible = plan_data.get("bible") or {}
    outline = plan_data.get("outline") or []
    flat_chapters = [ch for vol in outline for ch in (vol.get("chapters") or []) if isinstance(ch, dict)]

    required = min(init_chapters, req.total_chapters or init_chapters)
    if len(flat_chapters) < required:
        warnings.append(f"首批计划 {required} 章，收到 {len(flat_chapters)} 章，建书后需补齐缺失章纲")

    if not _is_explicit_literary(req):
        tone_text = f"{bible.get('platform', '')} {plan_data.get('style_note', '')}"
        hit = [tok for tok in _LITERARY_TOKENS if tok in tone_text]
        if hit:
            warnings.append(f"未要求纯文学，但定调中出现了 {'/'.join(hit)}")

    cast = [c for c in (bible.get("supporting_cast") or []) if isinstance(c, dict) and c.get("name")]
    early_cast = [c for c in cast if int(c.get("intro_chapter") or 1) <= 3]
    if len(early_cast) > 4:
        warnings.append(f"前 3 章配角偏多（{len(early_cast)} 人），建议控制在 3~4 人内")

    early_text = " ".join(
        " ".join(str(ch.get(k) or "") for k in ("name", "summary", "cause", "goal", "choice", "cost", "effect", "complication"))
        for ch in flat_chapters[:3]
    )
    for c in cast:
        intro = int(c.get("intro_chapter") or 1)
        name = str(c["name"]).strip()
        if intro > 3 and name and name in early_text:
            warnings.append(f"角色「{name}」设定第 {intro} 章登场，但前 3 章章纲已提前提到")

    max_ch = max(len(flat_chapters), init_chapters)
    cast_names = {str(c["name"]).strip() for c in cast}
    prot_name = str((bible.get("protagonist") or {}).get("name") or "").strip()
    valid_owners = cast_names | ({prot_name} if prot_name else set())
    for ea in bible.get("emotion_agents") or []:
        if isinstance(ea, dict) and ea.get("name") and str(ea["name"]).strip() not in cast_names:
            warnings.append(f"情绪代理人「{ea['name']}」不在 supporting_cast 中")
    for fs in bible.get("foreshadowing_plan") or []:
        if not isinstance(fs, dict):
            continue
        owner = str(fs.get("owner") or "").strip()
        if owner and valid_owners and owner not in valid_owners:
            warnings.append(f"伏笔关联角色「{owner}」不在人物卡中")
        try:
            setup = int(fs.get("setup_chapter")) if fs.get("setup_chapter") is not None else None
            payoff = int(fs.get("payoff_chapter")) if fs.get("payoff_chapter") is not None else None
        except (TypeError, ValueError):
            warnings.append(f"伏笔章号非数字：{fs.get('seed', '')[:16]}")
            continue
        if setup is not None and payoff is not None:
            if setup < 1 or payoff < setup or payoff > max_ch:
                warnings.append(f"伏笔章号异常：setup={setup}, payoff={payoff}（首批共 {max_ch} 章）")
        for echo in fs.get("echo_chapters") or []:
            try:
                ec = int(echo)
            except (TypeError, ValueError):
                continue
            if ec < 1 or ec > max_ch:
                warnings.append(f"伏笔呼应章号越界：echo={ec}（首批共 {max_ch} 章）")
                break
    # 同姓称呼碰撞提醒
    surname_groups: dict[str, list[str]] = {}
    for nm in sorted(cast_names):
        if len(nm) >= 2:
            surname_groups.setdefault(nm[0], []).append(nm)
    for sur, members in surname_groups.items():
        if len(members) >= 3:
            warnings.append(f"配角同姓「{sur}」偏多（{'、'.join(members)}），易写混")

    # 简单核查章纲相邻重复（相同金额或核心动作原词复现仅提醒）
    for idx in range(1, len(flat_chapters)):
        prev_eff = str(flat_chapters[idx - 1].get("effect") or "")
        cur_sum = str(flat_chapters[idx].get("summary") or "")
        for m in re.findall(r"(?:收下|接到|签下|拿到).{1,8}(?:卡|单|钱|合同|委托)", prev_eff):
            if m in cur_sum:
                warnings.append(f"第 {idx}→{idx + 1} 章疑似重演已完成动作「{m}」")

    # 1. 年龄与往事年份交叉校验（如：主角 24 岁，孪生姐姐却 30 年前送养）
    from shared.chinese_numbers import parse_integer

    prot = bible.get("protagonist") or {}
    prot_age = None
    raw_age = prot.get("age")
    if raw_age is not None and str(raw_age).strip():
        age_m0 = re.search(r"([二三四五六七八九十\d]{1,3})", str(raw_age))
        prot_age = parse_integer(age_m0[1]) if age_m0 else None
    prot_blob = " ".join(str(prot.get(k) or "") for k in ("age", "personality", "motivation", "background", "bio", "description", "role")) + " " + str(bible.get("full_story") or "")
    if not prot_age:
        age_m = re.search(r"([二三四五六七八九十\d]{1,3})岁", prot_blob)
        prot_age = parse_integer(age_m[1]) if age_m else None
    if prot_age and 5 <= prot_age <= 120:
        cast_blob = " ".join(
            str(c.get(k) or "") for c in cast for k in ("name", "role", "description", "motivation")
        ) + " " + str(bible.get("full_story") or "")
        for tm in re.finditer(r"(?:孪生|双胞|同卵|同岁)[^。！？；\n]{0,18}?([一二三四五六七八九十\d]{1,3})年前", cast_blob):
            yrs = parse_integer(tm[1])
            if yrs and yrs > prot_age:
                warnings.append(f"年龄与往事年份矛盾：主角约 {prot_age} 岁，但孪生/同岁人物涉及 {yrs} 年前事件")
                break

    # 2. 硬规则空间限制 vs 章纲外出行动
    rules_blob = "\n".join(str(r) for r in (bible.get("world_rules") or []))
    if re.search(r"只能在[^，。！？\n]{1,10}(?:内|里)", rules_blob):
        for idx, ch in enumerate(flat_chapters, 1):
            ch_txt = " ".join(str(ch.get(k) or "") for k in ("summary", "goal", "choice"))
            if re.search(r"按地址找到|出门找|走出.{0,4}(?:店|馆|屋)|赶到.{0,4}(?:家|村|镇|巷)", ch_txt):
                warnings.append(f"硬规则限制在室内/店内搜寻，但第 {idx} 章章纲写到外出找人")

    # 3. 伏笔账本 setup/payoff 章号 vs 章纲实际首次出现
    stop_tokens = ("一张", "一个", "一条", "一根", "一本", "发现", "确认", "埋设", "回收", "时候", "父亲", "主角", "自己", "东西", "线索")
    for fs in bible.get("foreshadowing_plan") or []:
        if not isinstance(fs, dict):
            continue
        seed = str(fs.get("seed") or "").strip()
        try:
            setup = int(fs.get("setup_chapter")) if fs.get("setup_chapter") is not None else None
            payoff = int(fs.get("payoff_chapter")) if fs.get("payoff_chapter") is not None else None
        except (TypeError, ValueError):
            continue
        # 提取 3~6 字辨识度高的连续汉字名词片段
        chunks = [c for c in re.findall(r"[\u4e00-\u9fff]{2,8}", seed) if c not in stop_tokens]
        keys = [(c[-4:] if len(c) > 4 else c).lstrip("的了之") for c in chunks if len(c) >= 3]
        if setup and setup > 1 and keys:
            for ch_idx in range(1, min(setup, len(flat_chapters) + 1)):
                ch_txt = " ".join(str(flat_chapters[ch_idx - 1].get(k) or "") for k in ("name", "summary", "effect"))
                hit_key = next((k for k in keys if len(k) >= 3 and k in ch_txt), None)
                if hit_key:
                    warnings.append(f"伏笔「{hit_key}」记第 {setup} 章埋设，但第 {ch_idx} 章章纲已提前出现")
                    break
        if payoff and payoff >= 4 and flat_chapters:
            ch1_txt = " ".join(str(flat_chapters[0].get(k) or "") for k in ("summary", "effect"))
            payoff_txt = str(fs.get("payoff") or "")
            if ("两个" in payoff_txt or "一模一样" in payoff_txt) and re.search(r"两个.{0,4}(?:自己|一模一样)", ch1_txt):
                warnings.append(f"伏笔「{seed[:12]}」记第 {payoff} 章回收，但第 1 章章纲已提前看清")

    # 4. 主角卡性别与代词冲突校验（只检查主角自身卡片字段，避免配角代词误报）
    prot_gender = str(prot.get("gender") or "").strip()
    prot_self_blob = " ".join(
        str(prot.get(k) or "") for k in ("personality", "motivation", "starting_state", "arc", "fear", "desire", "drive", "inner_conflict", "pain_point")
    )
    if prot_gender in ("男", "女"):
        wrong = "她" if prot_gender == "男" else "他"
        wrong_call = "小丫头|姑娘|丫头|女人" if prot_gender == "男" else "小伙子|小子|男人"
        if re.search(rf"(?:驱使|逼得|让|迫使){wrong}|^{wrong}|[，。；]{wrong}(?:决定|只|想|怕)", prot_self_blob):
            warnings.append(f"主角性别标注为「{prot_gender}」，但主角卡自身字段使用了「{wrong}」")
        if re.search(wrong_call, str(bible.get("full_story") or "")) and prot_name:
            story_full = str(bible.get("full_story") or "")
            for m in re.finditer(rf"{re.escape(prot_name)}[^。！？\n]{{0,18}}?({wrong_call})", story_full):
                span = story_full[m.start() + len(prot_name):m.start(1)]
                if re.search(
                    r"发现|看[到见]|遇到|遇见|撞见|认出|盯着|看着|望见|瞥见|找[到着]?|救[了出]?|追[查逐]?|躲[避着]?|怀疑|面对|质问|打听|调查|听说|多出|出现|站在|站着|坐着|走来|进来|走进|对方|那[位个]|照片里|画面里|底片[里上]|门外|窗外|门口|[：:]",
                    span,
                ) and not re.search(r"[喊骂问说笑叫嘲冷哼道][：:]\s*[“「\"]", span):
                    continue
                warnings.append(f"主角性别标注为「{prot_gender}」，但故事总览疑似称其「{m[1]}」")
                break
    elif ("他" in prot_self_blob) and ("她" in prot_self_blob) and not any(
        str(c.get("name") or "") in prot_self_blob for c in cast if c.get("name")
    ):
        warnings.append("主角卡未标注 gender，且自身字段同时混用「他」和「她」")

    # 5. 同章道具归属冲突（如：取走底片 + 卖底片/买底片，且未写副本/归还）
    for idx, ch in enumerate(flat_chapters, 1):
        ch_txt = " ".join(str(ch.get(k) or "") for k in ("summary", "choice", "effect"))
        if re.search(r"副本|复印|另一[卷张份把]|备份|留底|归还|抢回|讨回|未取走|没拿走", ch_txt):
            continue
        for tm in re.finditer(r"(?:取走|带走|拿走)(?:那|这)?(?:一?[卷张份把个本枚件])?([\u4e00-\u9fff]{2,8})", ch_txt):
            obj = re.sub(r"(?:离开|出门|回家|走人|走了|后|并|又|去|来|了)$", "", tm[1])
            for tail_len in (2, 3):
                core = obj[-tail_len:] if len(obj) >= tail_len else ""
                if core and core not in ("自己", "东西", "行李", "孩子", "女孩", "男孩", "老人", "尸体"):
                    if re.search(rf"(?:出价|花钱|买下|购买|卖掉|出售|买|卖)[^，。；]{{0,4}}{re.escape(core)}", ch_txt):
                        warnings.append(f"第 {idx} 章道具归属冲突：「{core}」前文被取走/带走，同章又出现买卖/交易")
                        break

    # 6. 近期合影/全家福与角色“早已失踪/遇害”时间线提醒（仅提示核对，不自动改写）
    story_txt = str(bible.get("full_story") or "")
    if re.search(r"(?:十八岁|生日|今年|刚拍|最近)[^。！？\n]{0,16}(?:全家福|合影|合照)", story_txt):
        for role_label, aliases in (("母亲", r"(?:母亲|她妈|他妈|妈妈)"), ("父亲", r"(?:父亲|她爸|他爸|爸爸)")):
            if (
                re.search(rf"{aliases}[^。！？\n]{{0,12}}(?:周岁前|幼年|童年|多年前|早已)[^。！？\n]{{0,6}}(?:失踪|去世|遇害|死亡|身亡)", story_txt)
                and re.search(rf"(?:全家福|合影|合照|照片里)[^。！？\n]{{0,32}}{aliases}|{aliases}[^。！？\n]{{0,12}}(?:出现在|站在)[^。！？\n]{{0,8}}(?:全家福|合影|合照)", story_txt)
            ):
                warnings.append(f"时间线待核：{role_label}此前已标注失踪/离世多年，但总览又称其出现在近期全家福/合影中")
                break

    # 7. 禁泄项（forbidden）与早于揭晓章的章名自相矛盾（如 forbidden 写“直到第8章揭晓林微身份”，但第7章章名叫《林微的真话》）
    for fb in bible.get("forbidden") or []:
        fb_txt = str(fb or "").strip()
        if not fb_txt or not re.search(r"身份|真凶|暴露|揭晓|揭示|隐瞒|伪装|秘密|真相|背叛", fb_txt):
            continue
        reveal_m = re.search(
            r"(?:直到|必须到|不得在|只能在)\s*第\s*([一二三四五六七八九十\d]{1,3})\s*章(?:之前|前|才|揭晓|揭示|公开|说出|露面|查明)?",
            fb_txt,
        )
        if not reveal_m:
            continue
        reveal_ch = parse_integer(reveal_m[1])
        if not reveal_ch or reveal_ch <= 1:
            continue
        for c in cast:
            cname = str(c.get("name") or "").strip()
            if len(cname) < 2 or cname not in fb_txt:
                continue
            if re.search(rf"被\s*{re.escape(cname)}|{re.escape(cname)}\s*(?:或读者|察觉|确认|知道|发现|提前)", fb_txt):
                continue
            for idx, ch in enumerate(flat_chapters[:reveal_ch - 1], 1):
                ch_name = str(ch.get("name") or "").strip()
                if cname in ch_name:
                    warnings.append(f"第 {idx} 章章名提前暴露禁泄：章名「{ch_name}」包含禁泄角色「{cname}」（第 {reveal_ch} 章才揭晓）")
                    break

    return warnings


def merge_staged_outline(
    stage1: dict[str, Any],
    stage2: dict[str, Any],
    stage3: dict[str, Any],
    stage4: dict[str, Any],
    req: StagedBuildRequest,
) -> dict[str, Any]:
    """将四步 JSON 合并为 story_bootstrap.create_story_from_outline 兼容结构。"""
    full_story = str(stage3.get("repaired_full_story") or "").strip() or str(stage1.get("full_story") or "").strip()
    repaired_roles = stage3.get("repaired_roles") if isinstance(stage3.get("repaired_roles"), dict) else {}
    supporting = []
    for c in stage2.get("supporting_cast") or []:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            continue
        item = dict(c)
        name = str(item["name"]).strip()
        if str(repaired_roles.get(name) or "").strip():
            item["role"] = str(repaired_roles[name]).strip()
        try:
            item["intro_chapter"] = max(1, int(item.get("intro_chapter") or 1))
        except (TypeError, ValueError):
            item["intro_chapter"] = 1
        supporting.append(item)

    bible = {
        "full_story": full_story,
        "platform": req.platform.strip(),
        "core_experience": str(stage1.get("core_experience") or "").strip(),
        "value_tracks": stage1.get("value_tracks") or [],
        "golden_finger": str(stage1.get("golden_finger") or req.golden_finger or "无").strip(),
        "protagonist": stage2.get("protagonist") or {},
        "core_conflict": str(stage1.get("core_conflict") or "").strip(),
        "mainline": stage1.get("mainline") or {},
        "world_rules": [str(r).strip() for r in (stage3.get("world_rules") or []) if str(r).strip()],
        "supporting_cast": supporting,
        "emotion_agents": stage2.get("emotion_agents") or [],
        "foreshadowing_plan": stage3.get("foreshadowing_plan") or [],
        "forbidden": [str(x).strip() for x in (stage3.get("forbidden") or []) if str(x).strip()],
    }
    if req.word_count > 0:
        bible["word_count"] = req.word_count
    if req.total_chapters > 0:
        bible["total_chapters"] = req.total_chapters

    # 严格遵守 total_chapters（如短篇设了 8 章，裁切超出章节，避免 story_bootstrap 报 BadRequest）
    raw_outline = stage4.get("outline") or []
    if req.total_chapters > 0:
        capped_outline: list[dict[str, Any]] = []
        remaining = req.total_chapters
        for vol in raw_outline:
            if not isinstance(vol, dict) or remaining <= 0:
                continue
            chs = [c for c in (vol.get("chapters") or []) if isinstance(c, dict)]
            if len(chs) > remaining:
                chs = chs[:remaining]
            if chs:
                capped_outline.append({**vol, "chapters": chs})
                remaining -= len(chs)
        raw_outline = capped_outline

    return {
        "title": str(req.title.strip() or stage1.get("title") or "未命名作品"),
        "style_note": str(stage1.get("style_note") or "").strip(),
        "premise": str(stage1.get("premise") or "").strip(),
        "bible": bible,
        "outline": raw_outline,
    }


async def _call_stage_json(
    system_prompt: str,
    user_prompt: str,
    cfg: TextModelConfig,
    stage_name: str,
    *,
    max_tokens: int = 3600,
    thinking_mode: str = "off",
) -> dict[str, Any]:
    from app.services.text_model import reasoning_extra_for_effort, reasoning_headroom, resolve_reasoning_effort

    last_exc: Exception | None = None
    eff_mode = (thinking_mode or "off").strip().lower()
    for attempt in range(1, 3):
        try:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            if eff_mode == "off":
                raw = await complete_chat(
                    messages,
                    cfg,
                    timeout=120,
                    max_tokens=max_tokens,
                    disable_reasoning=True,
                )
            elif eff_mode in ("medium", "high"):
                resolved = resolve_reasoning_effort(cfg, eff_mode)
                extra = reasoning_extra_for_effort(cfg, resolved)
                eff_max = max_tokens + reasoning_headroom(resolved)
                raw = await complete_chat(
                    messages,
                    cfg,
                    timeout=180 if resolved == "high" else 150,
                    max_tokens=eff_max,
                    extra_body=extra,
                    disable_reasoning=(resolved == "off"),
                )
            else:
                raw = await _complete_with_bounded_thinking(
                    messages,
                    cfg,
                    timeout=120,
                    max_tokens=max_tokens + reasoning_headroom("low"),
                    budget_tokens=1024,
                    respect_cfg_effort=False,
                )
            return parse_llm_json(raw, expect=dict)
        except (EmptyModelResponse, LLMJSONParseError, TimeoutError, UpstreamError) as exc:
            last_exc = exc
            logger.warning("分阶段建书 %s 第 %d 次失败: %s", stage_name, attempt, exc)
    raise UpstreamError(f"建书阶段「{stage_name}」生成失败，请重试") from last_exc


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _cast_preview(characters: dict[str, Any]) -> list[dict[str, str]]:
    """只展示主角和两位主要配角，不传递隐藏设定或伏笔答案。"""
    people = []
    for index, person in enumerate([characters.get("protagonist"), *(characters.get("supporting_cast") or [])]):
        if not isinstance(person, dict) or not str(person.get("name") or "").strip():
            continue
        people.append({
            "name": str(person["name"]).strip()[:32],
            "role": ("主角" if index == 0 else str(person.get("role") or "配角"))[:48],
            "goal": str(person.get("desire") or person.get("motivation") or person.get("function") or "")[:140],
        })
        if len(people) == 3:
            break
    return people


def _apply_staged_patches(
    stage1: dict[str, Any],
    stage2: dict[str, Any],
    stage3: dict[str, Any],
    stage4: dict[str, Any],
    patches: list[Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], int]:
    """按 {scope, field, before, after} 逐条核验命中后局部修补，防止全文重写误伤无关设定。"""
    import copy

    s1, s2, s3, s4 = copy.deepcopy(stage1), copy.deepcopy(stage2), copy.deepcopy(stage3), copy.deepcopy(stage4)
    applied = 0
    for patch in patches[:12]:
        if not isinstance(patch, dict):
            continue
        scope = str(patch.get("scope") or "").strip().lower()
        field = str(patch.get("field") or "").strip()
        before = patch.get("before")
        after = patch.get("after")
        if before is None or after is None or before == after:
            continue

        if scope == "protagonist" and isinstance(s2.get("protagonist"), dict) and field:
            prot = s2["protagonist"]
            cur = prot.get(field)
            if cur == before or (isinstance(cur, str) and isinstance(before, str) and before and before in cur):
                prot[field] = after if cur == before else cur.replace(before, str(after), 1)
                applied += 1
        elif scope == "cast" and field:
            target_name = str(patch.get("name") or "").strip()
            for item in s2.get("supporting_cast") or []:
                if isinstance(item, dict) and str(item.get("name") or "").strip() == target_name:
                    cur = item.get(field)
                    if cur == before or (isinstance(cur, str) and isinstance(before, str) and before and before in cur):
                        new_val = after if cur == before else cur.replace(before, str(after), 1)
                        item[field] = new_val
                        if field == "role" and isinstance(s3.get("repaired_roles"), dict) and target_name in s3["repaired_roles"]:
                            s3["repaired_roles"][target_name] = str(new_val).strip()
                        applied += 1
                    break
        elif scope == "full_story" and isinstance(before, str) and before:
            base = str(s3.get("repaired_full_story") or s1.get("full_story") or "")
            if before in base:
                s3["repaired_full_story"] = base.replace(before, str(after), 1)
                applied += 1
        elif scope == "foreshadowing" and field:
            needle = str(patch.get("seed_contains") or "").strip()
            for fs in s3.get("foreshadowing_plan") or []:
                if isinstance(fs, dict) and needle and needle in str(fs.get("seed") or ""):
                    if fs.get(field) == before or str(fs.get(field)) == str(before):
                        fs[field] = after
                        applied += 1
                    break
        elif scope == "chapter" and field:
            try:
                target_ch = int(patch.get("chapter"))
            except (TypeError, ValueError):
                continue
            idx = 0
            for vol in s4.get("outline") or []:
                if not isinstance(vol, dict):
                    continue
                for ch in vol.get("chapters") or []:
                    idx += 1
                    if idx == target_ch and isinstance(ch, dict):
                        cur = ch.get(field)
                        if cur == before or (isinstance(cur, str) and isinstance(before, str) and before and before in cur):
                            ch[field] = after if cur == before else cur.replace(before, str(after), 1)
                            applied += 1
                        break
    return s1, s2, s3, s4, applied


async def adjust_existing_plan(previous: dict, instruction: str, cfg: TextModelConfig) -> dict:
    """向导微调只提议修改现有字段。限定章节时不接受章外补丁。"""
    from shared.chinese_numbers import parse_integer

    chapters = [c for v in previous.get("outline") or [] for c in v.get("chapters") or []]
    if not chapters or not isinstance(previous.get("bible"), dict):
        raise UpstreamError("没有可调整的完整规划，请重新打开方案")
    numbers = r"[一二三四五六七八九十百零〇两\d]+"
    targets = set()
    for first, last in re.findall(rf"第\s*({numbers})\s*(?:章?\s*[-~—到至]\s*第?\s*({numbers})\s*)?章", instruction):
        start = parse_integer(first) or 0
        end = parse_integer(last) if last else start
        if not end or not 1 <= start <= end <= len(chapters):
            raise UpstreamError("指定章号超出当前章纲，已保留原方案")
        targets.update(range(start, end + 1))
    if not targets and re.search(r"最后一章|末章|大结局", instruction):
        targets.add(len(chapters))
    bible = previous["bible"]
    material = {"title": previous.get("title"), "premise": previous.get("premise"), "bible": bible,
                "chapters": [{**c, "number": i} for i, c in enumerate(chapters, 1)
                             if not targets or any(abs(t - i) <= 1 for t in targets)]}
    result = await _call_stage_json(
        '仅输出 {"patches":[...]}。每项提供 scope, field, before, after。before 必须与原字段或原文片段逐字一致。'
        '修改单章用 scope=chapter，chapter 为整数章号，field 为 name/summary/cause/goal/choice/cost/effect/complication。'
        '若未指定章节，还可以使用 protagonist，cast（提供 name），foreshadowing（提供 seed_contains），full_story，'
        '以及 book（field 为 title/premise/style_note）。不要改动作者没有提到的内容。',
        f"要求：{instruction}\n允许调整的章节：{sorted(targets) or '按要求'}\n原方案：{_dump(material)}",
        cfg, "微调现有规划", max_tokens=2400, thinking_mode="off",
    )
    if not isinstance(result.get("patches"), list):
        raise UpstreamError("未返回可用的调整，已保留原方案")
    patches = []
    edited = dict(previous)
    for item in (result.get("patches") or [])[:12]:
        if not isinstance(item, dict):
            continue
        scope, field = item.get("scope"), item.get("field")
        before, after = item.get("before"), item.get("after")
        if not isinstance(scope, str) or (not isinstance(field, str) and scope != "full_story"):
            continue
        if not isinstance(before, (str, int)) or not isinstance(after, type(before)) or not str(after).strip():
            continue
        if targets and (scope != "chapter" or str(item.get("chapter")) not in map(str, targets)):
            continue
        if scope == "chapter" and field not in ("name", "summary", "cause", "goal", "choice", "cost", "effect", "complication"):
            continue
        if scope == "book":
            if field in ("title", "premise", "style_note") and edited.get(field) == before and isinstance(after, str):
                edited[field] = after
        else:
            patches.append(item)
    _, people, rules, detail, applied = _apply_staged_patches(
        {}, {"protagonist": bible.get("protagonist"), "supporting_cast": bible.get("supporting_cast")},
        {"repaired_full_story": bible.get("full_story"), "foreshadowing_plan": bible.get("foreshadowing_plan")},
        {"outline": previous["outline"]}, patches,
    )
    if not applied and edited == previous:
        raise UpstreamError("未找到符合调整范围的改动，已保留原方案")
    edited["outline"] = detail["outline"]
    edited["bible"] = {**bible, **{k: v for k, v in people.items() if k in bible}}
    for key, source in (("full_story", "repaired_full_story"), ("foreshadowing_plan", "foreshadowing_plan")):
        if key in bible:
            edited["bible"][key] = rules[source]
    return edited


async def generate_staged_outline(
    req: StagedBuildRequest,
    cfg: TextModelConfig,
    *,
    on_stage: Callable[[str], None] | None = None,
    on_preview: Callable[[dict[str, Any]], None] | None = None,
    thinking_mode: str = "hybrid",
) -> tuple[dict[str, Any], StagedBuildReport]:
    """执行四阶段建书并做确定性校验，返回 (plan_data, report)。

    thinking_mode:
    - "hybrid"（默认）：前两步 off（快），后两步 low（稳逻辑与首章钩子）；
    - "off" / "low" / "medium" / "high"：四步统一走对应档位（绝不静默把 medium/high 降为 off）。
    """
    init_chapters = _target_initial_chapters(req.length, req.total_chapters)
    brief = _brief_text(req, init_chapters)
    report = StagedBuildReport()
    tm = (thinking_mode or "hybrid").strip().lower()
    if tm not in ("off", "low", "medium", "high", "hybrid"):
        tm = "hybrid"

    def mode_for(stage: str) -> str:
        if tm == "hybrid":
            return "low" if stage in ("rules_audit", "outline") else "off"
        return tm

    def _notify(name: str) -> None:
        report.stages.append(name)
        if on_stage:
            on_stage(name)

    _notify("premise")
    stage1 = await _call_stage_json(_STAGE1_PREMISE, brief, cfg, "定调与前提", max_tokens=2800, thinking_mode=mode_for("premise"))
    if not str(stage1.get("premise") or "").strip():
        raise UpstreamError("定调与前提阶段缺少 premise，请重试")

    if on_preview:
        on_preview({key: str(stage1.get(key) or "").strip()[:350] for key in ("title", "premise", "core_conflict")})
    _notify("characters")
    stage2_prompt = f"{brief}\n\n【已锁定：定调与故事前提】\n{_dump(stage1)}"
    stage2 = await _call_stage_json(_STAGE2_CHARACTERS, stage2_prompt, cfg, "核心人物卡", max_tokens=3200, thinking_mode=mode_for("characters"))
    if not isinstance(stage2.get("protagonist"), dict) or not stage2.get("supporting_cast"):
        raise UpstreamError("人物卡阶段缺少主角或配角，请重试")

    if on_preview:
        on_preview({"people": _cast_preview(stage2)})
    _notify("rules_audit")
    stage3_prompt = (
        f"{brief}\n\n【已锁定：定调与故事前提】\n{_dump(stage1)}\n\n【已锁定：核心人物卡】\n{_dump(stage2)}"
    )
    stage3 = await _call_stage_json(_STAGE3_RULES_AUDIT, stage3_prompt, cfg, "硬规则与矛盾自检", max_tokens=3200, thinking_mode=mode_for("rules_audit"))
    report.audit_notes = [str(x).strip() for x in (stage3.get("audit_notes") or []) if str(x).strip()]

    audited_stage1 = dict(stage1)
    if str(stage3.get("repaired_full_story") or "").strip():
        audited_stage1["full_story"] = str(stage3["repaired_full_story"]).strip()

    # 将 Stage 3 修复后的角色身份同步给 Stage 4，防止章纲沿用修复前的冲突身份
    audited_stage2 = dict(stage2)
    repaired_roles = stage3.get("repaired_roles") if isinstance(stage3.get("repaired_roles"), dict) else {}
    if repaired_roles:
        synced_cast = []
        for c in stage2.get("supporting_cast") or []:
            if isinstance(c, dict):
                nm = str(c.get("name") or "").strip()
                new_role = str(repaired_roles.get(nm) or "").strip()
                synced_cast.append({**c, "role": new_role} if new_role else c)
        audited_stage2["supporting_cast"] = synced_cast

    if on_preview:
        on_preview({"people": _cast_preview(audited_stage2), "ruleCount": len(stage3.get("world_rules") or [])})
    _notify("outline")
    audit_block = (
        "\n\n【自检已修复说明（严禁回退到旧设定）】\n" + "\n".join(f"- {n}" for n in report.audit_notes)
        if report.audit_notes
        else ""
    )
    stage4_prompt = (
        f"{brief}\n\n"
        f"本次首批必须严格输出恰好 {init_chapters} 章（连续编号，单卷或多卷皆可），每章都有非空 summary/cause/goal/choice/cost/effect/complication。\n\n"
        "逐章对照主线中明确标注的章号。先安排完所有章节再填细节，不把后半程压缩进前几章。"
        "上一章结尾的持物人、去向、伤势和位置必须延续，换手须交代，已完成的事件不要重新安排。\n"
        f"【定调与故事前提】\n{_dump(audited_stage1)}\n\n"
        f"【核心人物卡（严守 intro_chapter 出场纪律）】\n{_dump(audited_stage2)}\n\n"
        f"【世界硬规则、伏笔与禁泄项】\n{_dump({k: stage3.get(k) for k in ('world_rules', 'foreshadowing_plan', 'forbidden')})}"
        f"{audit_block}"
    )
    stage4 = await _call_stage_json(_STAGE4_OUTLINE, stage4_prompt, cfg, "首批章纲", max_tokens=4200, thinking_mode=mode_for("outline"))
    outline = stage4.get("outline")
    if not isinstance(outline, list) or not any((v or {}).get("chapters") for v in outline if isinstance(v, dict)):
        raise UpstreamError("首批章纲为空，请重试")

    plan_data = merge_staged_outline(stage1, stage2, stage3, stage4, req)
    if on_preview:
        chapters = []
        for volume in plan_data["outline"]:
            if not isinstance(volume, dict):
                continue
            for chapter in volume.get("chapters") or []:
                if isinstance(chapter, dict) and chapter.get("summary"):
                    chapters.append({"name": str(chapter.get("name") or "")[:60], "summary": str(chapter["summary"])[:180]})
                if len(chapters) == 3:
                    break
            if len(chapters) == 3:
                break
        on_preview({"chapters": chapters})
    cast = plan_data["bible"]["supporting_cast"]
    report.total_cast_count = len(cast)
    report.early_cast_count = sum(1 for c in cast if int(c.get("intro_chapter") or 1) <= 3)
    report.chapter_count = sum(len(v.get("chapters") or []) for v in plan_data["outline"] if isinstance(v, dict))
    report.warnings = validate_staged_consistency(plan_data, req, init_chapters)

    # 若跨产物校验检出矛盾，改用结构化局部补丁（before 命中才替换，零全文重写误伤）。
    fixable_warns = [
        w for w in report.warnings
        if any(tag in w for tag in ("提前提到", "年龄与往事年份矛盾", "硬规则限制在室内", "埋设，但第", "提前看清", "道具归属冲突", "主角性别", "混用「他」和「她」", "章名提前暴露禁泄"))
    ]
    if fixable_warns:
        try:
            warn_lines = "\n".join(f"- {w}" for w in fixable_warns[:8])
            fix_prompt = (
                "以下跨阶段一致性问题请用最小局部补丁修齐（禁止重写整份大纲）：\n"
                f"{warn_lines}\n\n"
                "只输出 JSON：{\"patches\":[...]}，每条 patch 必须命中原文 before 才会被应用，支持 5 种 scope：\n"
                "- {\"scope\":\"protagonist\",\"field\":\"age|gender|...\",\"before\":原值,\"after\":新值}\n"
                "- {\"scope\":\"cast\",\"name\":\"角色名\",\"field\":\"role|age|gender|...\",\"before\":原值,\"after\":新值}\n"
                "- {\"scope\":\"full_story\",\"before\":\"待改原句片段\",\"after\":\"替换片段\"}\n"
                "- {\"scope\":\"foreshadowing\",\"seed_contains\":\"伏笔关键词\",\"field\":\"setup_chapter|payoff_chapter\",\"before\":原章号,\"after\":新章号}\n"
                "- {\"scope\":\"chapter\",\"chapter\":章号,\"field\":\"name|summary|goal|choice|effect\",\"before\":\"待改原句片段\",\"after\":\"替换片段\"}\n\n"
                f"{_dump({'protagonist': stage2.get('protagonist'), 'supporting_cast': plan_data['bible']['supporting_cast'], 'world_rules': plan_data['bible']['world_rules'], 'foreshadowing_plan': plan_data['bible']['foreshadowing_plan'], 'full_story': plan_data['bible']['full_story'], 'outline': plan_data['outline']})}"
            )
            repaired = await _call_stage_json(
                _STAGE4_OUTLINE,
                fix_prompt,
                cfg,
                "修正跨阶段一致性",
                max_tokens=1600,
                thinking_mode="off",
            )
            patches = repaired.get("patches") if isinstance(repaired, dict) else None
            if isinstance(patches, list) and patches:
                p_s1, p_s2, p_s3, p_s4, applied_n = _apply_staged_patches(
                    audited_stage1, audited_stage2, stage3, stage4, patches,
                )
                if applied_n > 0:
                    cand_plan = merge_staged_outline(p_s1, p_s2, p_s3, p_s4, req)
                    cand_count = sum(len(v.get("chapters") or []) for v in cand_plan["outline"] if isinstance(v, dict))
                    if cand_count == report.chapter_count:
                        cand_warnings = validate_staged_consistency(cand_plan, req, init_chapters)
                        if len(cand_warnings) < len(report.warnings):
                            fixed_n = len(report.warnings) - len(cand_warnings)
                            plan_data = cand_plan
                            report.warnings = cand_warnings
                            report.audit_notes.append(f"已自动修复 {fixed_n} 项跨阶段一致性问题（局部补丁 {applied_n} 处）")
        except Exception as exc:  # noqa: BLE001
            logger.warning("修正跨阶段一致性跳过: %s", exc)
    return plan_data, report
