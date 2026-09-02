"""官方风格预设（seed 进 prompt_templates，kind=official）。

风格层模板 = 注入写作引擎的「风格指令」，叠加在硬约束（视角/出场纪律/节拍卡）
与记忆层（锚点）之上；不含任何绕过硬约束的指令。
"""
from __future__ import annotations

from app.services.deai_rules import STYLE_RULES

# 番茄网文·快节奏（对话主导 / 爽点 / 大白话；与 STYLE_RULES 叠加）
TOMATO_FAST = """【风格指令：番茄网文·快节奏】
- 开篇 50 字内必须是冲突性对话直接切入，结尾必须是留悬念的钩子对话，不总结、不抒情、不展望；
- 对话占比 ≥70%：短句发力、中长句铺陈，快慢交替；对话口语化，带语气词（呗/嘛/哈/呢），允许停顿、口误、改口；
- 情绪流严格执行「前三番压制、最后一震释放」：压抑逐层加码，释放点精准戳中爽点，反转必须有剧情支撑；
- 打脸四拍：铺垫轻蔑（对方具体台词）→ 反差展示（短而清楚）→ 当面反馈（对方具体失态）→ 主角回应（短台词或姿态收账）；
- 每段不超过 80 字，长句不超过 150 字；每约 2000 字至少一个爽点，相邻爽点类型轮换；
- 反派被压制后保留后续行动（放狠话/记仇/第二方案），不得无理由消失。"""

# 女频古言·典雅细腻（对话克制 / 以景衬情 / 感官代心理）
FEMALE_GUYAN = """【风格指令：女频古言·典雅细腻】
- 语言雅致克制，多用四字短语与古典意象，句式长短错落，古韵不晦涩、雅致不堆砌；
- 环境以景衬情：用具象的器物、光影、气味烘托氛围，不写「很漂亮」「很奢华」这类直白评价；
- 人物：服饰、发髻、配饰符合身份品级；以细微动作、神态藏情绪，替代直白心理独白；
- 对话贴合身份教养：闺秀言语得体、仆从措辞谦卑；禁用现代口语、网络梗与西式表达；
- 心理用感官传递（指尖泛凉、心口微窒、喉间发涩），少用「她觉得/她认为」；
- 禁止男频式直白打脸，保留女性视角的细腻与分寸感；感情推进写心动瞬间与边界试探，不写直球告白。"""

# 文学向·留白克制（文学平台专用）
LITERARY_STYLE = """【风格指令：文学向·留白克制】
- 潜台词藏在动作、选择、物件里，不点题、不说教，主题从行为与后果中显现；
- 比喻必须来自人物经验与作品世界，禁用通用网文意象；
- 对话可回避、停顿、答非所问，但每段都改变关系、信息或行动可能；
- 结尾避免「原来/他终于明白/生活还要继续」式总结，用余波与留白收束；
- 情绪首章强度 4-5，可用单峰上扬或波浪曲线，不为「文学感」让全篇低温。"""


def official_presets() -> list[dict]:
    """官方模板清单（name 唯一；启动时 upsert，不覆盖用户对官方模板的修改前提
    是不允许改官方模板——官方模板一律不可修改）。"""
    return [
        {
            "name": "番茄网文·快节奏",
            "description": "对话主导、打脸四拍、爽点轮换的快节奏网文风格（与去AI味规则叠加使用）",
            "content": TOMATO_FAST,
            "tags": "番茄,男频,快节奏,爽文",
        },
        {
            "name": "女频古言·典雅细腻",
            "description": "以景衬情、感官代心理、对话贴合身份的古言风格",
            "content": FEMALE_GUYAN,
            "tags": "女频,古言,细腻,言情",
        },
        {
            "name": "文学向·留白克制",
            "description": "潜台词藏在动作与物件里、结尾留白的文学风格",
            "content": LITERARY_STYLE,
            "tags": "文学,留白,严肃文学",
        },
    ]


def ensure_official_presets(db) -> None:
    """启动时确保官方模板存在（按 name upsert；官方模板内容随版本更新）。"""
    from app.models.prompt_template import KIND_OFFICIAL, PromptTemplate

    existing = {
        t.name: t
        for t in db.query(PromptTemplate).filter(PromptTemplate.kind == KIND_OFFICIAL).all()
    }
    for preset in official_presets():
        row = existing.get(preset["name"])
        if row is None:
            db.add(PromptTemplate(
                name=preset["name"],
                description=preset["description"],
                content=preset["content"],
                tags=preset["tags"],
                kind=KIND_OFFICIAL,
                creator_id=None,
            ))
        else:
            row.description = preset["description"]
            row.content = preset["content"]
            row.tags = preset["tags"]
    db.commit()


def render_style_layer(template_content: str | None) -> str:
    """把模板内容渲染成引擎注入文本（无模板时返回空串）。

    去AI味硬规则（STYLE_RULES）始终生效；模板作为风格层叠加其后。
    """
    parts = [STYLE_RULES]
    if template_content and template_content.strip():
        parts.append(template_content.strip())
    return "\n\n".join(parts)
