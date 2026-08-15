#!/usr/bin/env python3
"""番茄加密字体破解：字形轮廓匹配。

番茄 web 端把部分字符替换成私用区码点（U+E000+），并提供一个子集字体
（cmap 只含私用区映射，glyph 是真实字形）。破解 = 把每个私用区 glyph 的
轮廓与系统参考字体（宋体）的汉字轮廓逐一比对，找出相同字形 → 真实字符。

产物：JSON 映射表 {私用区码点: 真实字符}，供抓取脚本解码。
用法：python fanqie_font_decoder.py <woff文件> [输出json]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.pens.recordingPen import RecordingPen

REF_FONT = "/System/Library/Fonts/Supplemental/Songti.ttc"


def glyph_points(font: TTFont, glyph_name: str) -> tuple[float, tuple[float, float, float, float], tuple[float, ...]]:
    """返回 (advance_width, bbox, 规范化坐标序列)。"""
    gs = font.getGlyphSet()
    g = gs[glyph_name]
    pen = RecordingPen()
    g.draw(pen)
    pts: list[float] = []
    for _op, values in pen.value:
        for p in values:
            pts.extend(p)
    if not pts:
        return g.width, (0, 0, 0, 0), ()
    xs = pts[0::2]
    ys = pts[1::2]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    w = bbox[2] - bbox[0] or 1.0
    h = bbox[3] - bbox[1] or 1.0
    # 归一化到 [0,1000]x[0,1000] 并量化到整数（容差）
    norm: list[float] = []
    for i in range(0, len(pts), 2):
        norm.append(round((pts[i] - bbox[0]) / w * 1000))
        norm.append(round((pts[i + 1] - bbox[1]) / h * 1000))
    return g.width, bbox, tuple(norm)


def main() -> int:
    enc_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else enc_path.with_suffix(".json")

    t0 = time.time()
    enc = TTFont(str(enc_path))
    cmap = enc.getBestCmap()
    pua = sorted(cp for cp in cmap if 0xE000 <= cp <= 0xF8FF)
    print(f"加密字体私用区码点: {len(pua)} 个", flush=True)

    ref = TTFont(REF_FONT, fontNumber=0)
    ref_cmap = ref.getBestCmap()
    # glyph -> 字符（同 glyph 多码点取第一个汉字）
    ref_glyph_char: dict[str, str] = {}
    for cp, gn in ref_cmap.items():
        if 0x4E00 <= cp <= 0x9FFF and gn not in ref_glyph_char:
            ref_glyph_char[gn] = chr(cp)
    print(f"参考字体汉字 glyph: {len(ref_glyph_char)} 个，提取轮廓中…", flush=True)

    ref_data: dict[str, tuple[float, tuple, tuple]] = {}
    for gn in ref_glyph_char:
        try:
            ref_data[gn] = glyph_points(ref, gn)
        except Exception:
            continue
    print(f"参考轮廓提取完成: {len(ref_data)} 个 ({time.time()-t0:.1f}s)", flush=True)

    # 按 (advance 量化, bbox 宽高比量化) 建粗筛索引
    from collections import defaultdict
    coarse = defaultdict(list)
    for gn, (adv, bbox, pts) in ref_data.items():
        bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        ratio = round(bw / bh, 2) if bh else 0
        coarse[(round(adv / 100) * 100, ratio)].append(gn)
    print(f"粗筛索引组数: {len(coarse)}", flush=True)

    mapping: dict[int, str] = {}
    matched = 0
    for cp in pua:
        gn = cmap[cp]
        try:
            adv, bbox, pts = glyph_points(enc, gn)
        except Exception:
            continue
        if not pts:
            continue
        bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        ratio = round(bw / bh, 2) if bh else 0
        candidates = coarse.get((round(adv / 100) * 100, ratio), [])
        best: str | None = None
        for rgn in candidates:
            _adv, _bbox, rpts = ref_data[rgn]
            if len(rpts) != len(pts):
                continue
            if rpts == pts:
                best = ref_glyph_char[rgn]
                break
        if best:
            mapping[cp] = best
            matched += 1

    print(f"匹配成功: {matched}/{len(pua)} ({time.time()-t0:.1f}s)", flush=True)
    out_path.write_text(
        json.dumps({f"{cp:04X}": ch for cp, ch in mapping.items()}, ensure_ascii=False, indent=0),
        encoding="utf-8",
    )
    print(f"已保存: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
