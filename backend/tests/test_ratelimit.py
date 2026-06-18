"""
限流核心算法测试 —— 滑动窗口 + 配额解析。

不启动整个 FastAPI 应用，直接测 _Quota / _SlidingWindow（私有 API）。
原因：
- 滑动窗口是限流的"算法核心"，要保证它先正确。
- 中间件本身的集成行为（含 IP 提取 / 路径匹配）会在单独的 integration test 里覆盖。
"""
from __future__ import annotations

import pytest

from app.core.ratelimit import _Quota, _SlidingWindow  # type: ignore[attr-defined]


class TestQuotaParse:
    @pytest.mark.parametrize(
        ("raw", "count", "window"),
        [
            ("60/minute", 60, 60),
            ("5/second", 5, 1),
            ("1000/hour", 1000, 3600),
            ("3/day", 3, 86400),
            ("  10 / minute  ", 10, 60),  # 容忍空格
        ],
    )
    def test_valid_formats(self, raw: str, count: int, window: int):
        q = _Quota.parse(raw)
        assert q.count == count
        assert q.window_seconds == window

    @pytest.mark.parametrize("raw", ["", "abc", "10/", "/minute", "10/year", "10-minute"])
    def test_invalid_formats(self, raw: str):
        with pytest.raises(ValueError):
            _Quota.parse(raw)


class TestSlidingWindow:
    """虚拟时钟（手动传 now）让测试 100% 确定，不依赖 sleep。"""

    def test_first_hit_allowed(self):
        w = _SlidingWindow()
        quota = _Quota(count=3, window_seconds=60)
        allowed, retry = w.hit("g", "ip:1", quota, now=100.0)
        assert allowed is True
        assert retry == 0

    def test_within_quota_all_allowed(self):
        w = _SlidingWindow()
        quota = _Quota(count=3, window_seconds=60)
        for i, t in enumerate([100.0, 110.0, 120.0]):
            allowed, _ = w.hit("g", "ip:1", quota, now=t)
            assert allowed is True, f"hit #{i} at {t} should be allowed"

    def test_exceeding_quota_blocks_with_retry(self):
        w = _SlidingWindow()
        quota = _Quota(count=2, window_seconds=60)
        w.hit("g", "ip:1", quota, now=100.0)
        w.hit("g", "ip:1", quota, now=110.0)
        allowed, retry = w.hit("g", "ip:1", quota, now=120.0)
        assert allowed is False
        # 最早一次在 t=100，过期时间 t=160；当前 t=120，retry 应在 41 左右
        assert 35 <= retry <= 45

    def test_window_slides_old_entries_drop(self):
        """超过 window 的老记录会被清理，让新请求通过。"""
        w = _SlidingWindow()
        quota = _Quota(count=2, window_seconds=60)
        w.hit("g", "ip:1", quota, now=100.0)
        w.hit("g", "ip:1", quota, now=110.0)
        # t=200 时，前两次都已过期（cutoff=140 > 110）
        allowed, _ = w.hit("g", "ip:1", quota, now=200.0)
        assert allowed is True

    def test_different_keys_isolated(self):
        """ip:1 限流不影响 ip:2。"""
        w = _SlidingWindow()
        quota = _Quota(count=1, window_seconds=60)
        w.hit("g", "ip:1", quota, now=100.0)
        # ip:1 用满了，ip:2 仍应允许
        allowed_other, _ = w.hit("g", "ip:2", quota, now=100.0)
        assert allowed_other is True

    def test_different_groups_isolated(self):
        """ai_text 满了不影响 ai_image。"""
        w = _SlidingWindow()
        quota = _Quota(count=1, window_seconds=60)
        w.hit("ai_text", "ip:1", quota, now=100.0)
        allowed_other, _ = w.hit("ai_image", "ip:1", quota, now=100.0)
        assert allowed_other is True
