"""A/B去AI味对比测试：同一细纲，两条生成路线，同一模型，只剩提示词一个变量。

A路线（生产管线）：generate_chapter_beats（节拍卡）→ stream_chapter_body
    （注入 deai_rules.STYLE_RULES + 商业模式规则 + 目标字数）
B路线（提示词大汇总）：番茄黄金章节续写终极提示词 原文作 system，细纲作 user，单次直写。

用法：
    python scripts/ab_deai_test.py --route both --chapters 5,6,7
输出：
    小说文章/AB测试/{A管线|B汇总}_第N章_章名.txt   （发布级清洗后的正文，供检测器粘贴）
    scripts/ab_out/raw/                              （原始输出，含节拍卡/元标注，备查）
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.core.database import SessionLocal  # noqa: E402
from shared.models.llm_endpoint import LLMEndpointKind  # noqa: E402
from app.services.chapter_writer import (  # noqa: E402
    _strip_code_fence,
    generate_chapter_beats,
    stream_chapter_body,
)
from app.services.llm_endpoint_service import decode_api_key, get_active  # noqa: E402
from app.services.mode_rules import get_mode_rules  # noqa: E402
from app.services.text_model import TextModelConfig, stream_with_system  # noqa: E402

OUT_DIR = Path("/Users/lazily/Desktop/懒人写作/小说文章/AB测试")
RAW_DIR = BACKEND / "scripts" / "ab_out" / "raw"
XIANGANG_PATH = OUT_DIR / "细纲_第5-7章.md"
FANQIE_PROMPT_PATH = BACKEND / "scripts" / "ab_out" / "fanqie_prompt.txt"

GENRE = "都市男频·先婚后爱·扮猪吃虎"
AUDIENCE = "番茄男频读者"
TARGET_WORDS = 2000
USER_ID = 1


def build_cfg(user_id: int = USER_ID, endpoint_id: int | None = None) -> TextModelConfig:
    """endpoint_id 为空取该用户激活端点；指定时直接读该行（不改变应用的激活状态）。"""
    db = SessionLocal()
    try:
        if endpoint_id is None:
            e = get_active(db, user_id, LLMEndpointKind.text)
        else:
            from shared.models.llm_endpoint import LLMEndpoint

            e = db.get(LLMEndpoint, endpoint_id)
        if e is None:
            raise SystemExit("找不到可用的文本端点，先在网页里配置。")
        print(f"[cfg] 端点: {e.model} @ {e.base_url} (protocol={e.protocol})")
        return TextModelConfig(
            base_url=e.base_url,
            model=e.model,
            api_key=decode_api_key(e) or "",
            display_name=e.name,
            protocol=e.protocol,
        )
    finally:
        db.close()


def load_sections() -> tuple[str, str, str, dict[int, tuple[str, str]]]:
    """返回 (全文, 锚点, 前情, {章号: (章名, 本章细纲节选)})。"""
    full = XIANGANG_PATH.read_text(encoding="utf-8")
    anchors = full.split("### 人物卡（世界观锚点）", 1)[1].split("### 前情", 1)[0].strip()
    anchors = "### 人物卡（世界观锚点）" + anchors
    prev = full.split("### 前情（第4章结尾，上一章衔接用）", 1)[1].split("## 第5章", 1)[0].strip()
    chapters: dict[int, tuple[str, str]] = {}
    for m in re.finditer(r"## 第(\d)章 (.+?)（细纲）\n(.*?)(?=\n## 第\d章|\Z)", full, re.S):
        chapters[int(m.group(1))] = (m.group(2).strip(), m.group(3).strip())
    return full, anchors, prev, chapters


def strip_b_meta(text: str) -> str:
    """B路线发布级清洗：剥元标注行（标注：/伏笔回收：/本章完）与章名标题行。"""
    body = _strip_code_fence(text)
    lines = []
    for ln in body.splitlines():
        s = ln.strip()
        if s in ("<正文>", "</正文>", "（本章完）", "(本章完)"):
            continue
        if re.match(r"^[（(]?(标注|本章伏笔|伏笔回收|伏笔埋设|本章完)", s):
            continue
        if re.match(r"^#{0,6}\s*第\s*[一二三四五六七八九十百千\d]+\s*章", s) and len(s) < 40:
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


async def run_route_a(cfg, n: int, title: str, section: str, anchors: str, prev: str) -> str:
    chapter_title = f"第{n}章 {title}"
    print(f"[A] {chapter_title} 节拍卡生成中…")
    beats = await generate_chapter_beats(
        cfg,
        chapter_title=chapter_title,
        chapter_summary=section,
        prev_ending=prev,
        genre=GENRE,
        audience=AUDIENCE,
        anchors=anchors,
    )
    (RAW_DIR / f"A_第{n}章_beats.txt").write_text(beats or "（节拍卡为空，已降级直写）", encoding="utf-8")
    print(f"[A] {chapter_title} 正文生成中… (节拍卡 {len(beats)} 字)")
    body = await stream_chapter_body(
        cfg,
        chapter_title=chapter_title,
        chapter_summary=section,
        prev_ending=prev,
        genre=GENRE,
        audience=AUDIENCE,
        anchors=anchors,
        beats=beats,
        mode_rules=get_mode_rules("番茄"),
        target_words=TARGET_WORDS,
    )
    return body


async def run_route_b(cfg, n: int, title: str, full_xiangang: str, prev: str) -> str:
    chapter_title = f"第{n}章 {title}"
    print(f"[B] {chapter_title} 正文生成中…")
    system = FANQIE_PROMPT_PATH.read_text(encoding="utf-8")
    user = (
        f"【关联大纲与本章细纲（创作前必须严格贴合）】\n{full_xiangang}\n\n"
        f"【上一章结尾（必须无缝衔接）】\n{prev}\n\n"
        f"现在创作：第{n}章《{title}》。\n"
        f"按输出格式要求标注本章为「关联大纲第{n-4}事件的第1章」，写明伏笔回收与埋设，"
        f"正文约{TARGET_WORDS}字。"
    )
    chunks: list[str] = []
    async for delta in stream_with_system(
        [{"role": "user", "content": user}],
        cfg,
        system_prompt=system,
        timeout=300,
        max_tokens=8192,
    ):
        chunks.append(delta)
    return strip_b_meta("".join(chunks))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--route", choices=["A", "B", "both"], default="both")
    ap.add_argument("--chapters", default="5,6,7")
    ap.add_argument("--endpoint-id", type=int, default=None,
                    help="指定 llm_endpoints 表的端点 id（默认用激活端点）")
    ap.add_argument("--tag", default="", help="输出文件名附加标记（如 doubao）")
    args = ap.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cfg = build_cfg(endpoint_id=args.endpoint_id)
    full, anchors, prev, chapters = load_sections()

    for n in [int(x) for x in args.chapters.split(",")]:
        title, section = chapters[n]
        results: dict[str, str] = {}
        if args.route in ("A", "both"):
            results["A"] = await run_route_a(cfg, n, title, section, anchors, prev)
        if args.route in ("B", "both"):
            results["B"] = await run_route_b(cfg, n, title, full, prev)
        for route, body in results.items():
            tag = "A管线" if route == "A" else "B汇总"
            if args.tag:
                tag += f"_{args.tag}"
            (RAW_DIR / f"{route}_第{n}章{('_' + args.tag) if args.tag else ''}_raw.txt").write_text(
                body, encoding="utf-8"
            )
            out = OUT_DIR / f"{tag}_第{n}章_{title}.txt"
            out.write_text(body, encoding="utf-8")
            print(f"[done] {out.name}  {len(body)}字")


if __name__ == "__main__":
    asyncio.run(main())
