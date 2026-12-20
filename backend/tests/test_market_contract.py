"""扫榜模型输出必须满足前端展示与建书所需的结构。"""
import json

import pytest

from app.exceptions import BadRequest, UpstreamError
from app.services import market_service
from app.routers.market import (
    DissectIn,
    _parse_candidates,
    _parse_dissection,
    dissect_book,
)


def _dissection() -> dict:
    return {
        "items": [
            {"key": str(i), "label": f"批注{i}", "passed": True, "conclusion": "有效", "detail": "有据"}
            for i in range(6)
        ],
        "skeleton": "身份反差先行",
        "avoid": "避开人物设定",
    }


def _candidate(title: str) -> dict:
    return {
        "genre": "都市", "title": title, "hook": "主角反击", "hero": "失业主角",
        "golden_finger": "一次机会", "supporting": "旧友", "chapters": ["引入", "兑现", "反转"],
    }


def _make_executable(path):
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_node_binary_prefers_explicit_config(monkeypatch, tmp_path):
    node = _make_executable(tmp_path / "node")
    monkeypatch.setattr(market_service.settings, "lazily_node_bin", str(node))

    assert market_service._resolve_node_binary() == str(node)


def test_node_binary_falls_back_without_path(monkeypatch, tmp_path):
    node = _make_executable(tmp_path / "node")
    monkeypatch.setattr(market_service.settings, "lazily_node_bin", "")
    monkeypatch.setattr(market_service.shutil, "which", lambda _name: None)
    monkeypatch.setattr(market_service, "_fallback_node_binaries", lambda: [node])

    assert market_service._resolve_node_binary() == str(node)


def test_node_binary_rejects_invalid_explicit_config(monkeypatch, tmp_path):
    monkeypatch.setattr(
        market_service.settings,
        "lazily_node_bin",
        str(tmp_path / "missing-node"),
    )

    with pytest.raises(UpstreamError, match="LAZILY_NODE_BIN"):
        market_service._resolve_node_binary()


def test_node_subprocess_env_prepends_node_dir(monkeypatch, tmp_path):
    node = _make_executable(tmp_path / "node")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = market_service._node_subprocess_env(str(node))

    assert env["PATH"].split(market_service.os.pathsep)[:2] == [
        str(tmp_path),
        "/usr/bin",
    ]


def test_dissection_rejects_missing_or_duplicate_items():
    assert len(_parse_dissection(json.dumps(_dissection()))["items"]) == 6
    bad = _dissection()
    bad["items"] = bad["items"][:5]
    with pytest.raises(UpstreamError, match="六项批注"):
        _parse_dissection(json.dumps(bad))
    bad = _dissection()
    bad["items"][5]["key"] = bad["items"][0]["key"]
    with pytest.raises(UpstreamError, match="独立批注"):
        _parse_dissection(json.dumps(bad))


def test_candidates_reject_incomplete_or_wrong_count():
    good = {"candidates": [_candidate("甲"), _candidate("乙")], "reasoning": "不同题材"}
    assert len(_parse_candidates(json.dumps(good), 2)["candidates"]) == 2
    with pytest.raises(UpstreamError, match="要求 3 份"):
        _parse_candidates(json.dumps(good), 3)
    good["candidates"][0]["chapters"] = ["引入"]
    with pytest.raises(UpstreamError, match="前三章钩子"):
        _parse_candidates(json.dumps(good), 2)
    good["candidates"][0]["chapters"] = ["引入", "兑现", "反转"]
    good["candidates"][0]["hook"] = "   "
    with pytest.raises(UpstreamError, match="必要设定"):
        _parse_candidates(json.dumps(good), 2)


@pytest.mark.asyncio
async def test_dissect_refuses_empty_scraped_chapter_before_creating_task():
    body = DissectIn(title="标杆", chapters=[{"n": 1, "title": "第一章", "text": ""}])
    with pytest.raises(BadRequest, match="原文不完整"):
        await dissect_book(body, cfg=object(), user=object())


@pytest.mark.asyncio
async def test_empty_scraped_book_is_not_cached(monkeypatch):
    monkeypatch.setattr(market_service, "_CACHE", {})
    cached = []
    monkeypatch.setattr(market_service, "_cache_put", lambda key, value: cached.append(key))

    async def empty_book(*args):
        return {"title": "标杆", "chapters": [{"n": 1, "text": ""}]}

    monkeypatch.setattr(market_service, "_run_script", empty_book)
    with pytest.raises(UpstreamError, match="正文抓取不完整"):
        await market_service.fetch_book("12345678", chapters=3)
    assert cached == []


@pytest.mark.asyncio
async def test_invalid_cached_rank_is_refetched(monkeypatch):
    key = "rank:v3:qimao:boy:new:date:20:all"
    monkeypatch.setattr(market_service, "_CACHE", {key: (market_service.time.time(), {"books": []})})

    async def good_rank(*args):
        return {"label": "榜单", "books": [{"book_id": "12345678", "title": "标杆"}]}

    monkeypatch.setattr(market_service, "_run_script", good_rank)
    monkeypatch.setattr(market_service, "_cache_put", lambda key, value: None)
    result = await market_service.fetch_rank(top=20)
    assert result["books"][0]["title"] == "标杆"


@pytest.mark.asyncio
async def test_platform_rank_uses_platform_cache_key_and_script(monkeypatch):
    calls = []
    monkeypatch.setattr(market_service, "_CACHE", {})

    async def platform_rank(platform, command, *args):
        calls.append((platform, command, args))
        return {
            "label": "番茄榜",
            "books": [{"book_id": "7687889855119903768", "title": "番茄标杆"}],
        }

    monkeypatch.setattr(market_service, "_run_platform_script", platform_rank)
    monkeypatch.setattr(market_service, "_cache_put", lambda key, value: None)
    result = await market_service.fetch_rank(
        platform="fanqie", top=10, category="1014",
    )

    assert result["books"][0]["title"] == "番茄标杆"
    assert calls[0][0:2] == ("fanqie", "rank")
    assert "--top=10" in calls[0][2]
    assert "--category=1014" in calls[0][2]


@pytest.mark.asyncio
async def test_platform_book_dispatches_platform_script(monkeypatch):
    calls = []
    monkeypatch.setattr(market_service, "_CACHE", {})

    async def platform_book(platform, command, *args):
        calls.append((platform, command, args))
        return {
            "platform": platform,
            "title": "起点标杆",
            "book_id": "1035420986",
            "chapters": [{"n": 1, "title": "第一章", "text": "正文"}],
        }

    monkeypatch.setattr(market_service, "_run_platform_script", platform_book)
    monkeypatch.setattr(market_service, "_cache_put", lambda key, value: None)
    result = await market_service.fetch_book(
        "1035420986", platform="qidian", chapters=5,
    )

    assert result["title"] == "起点标杆"
    assert calls[0][0:2] == ("qidian", "book")
    assert calls[0][2][0] == "1035420986"
    assert "--chapters=5" in calls[0][2]
