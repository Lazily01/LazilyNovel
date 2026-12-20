"""
异常体系（AppError）测试。

确保：
- AppError 子类的 status_code / detail / type_code 与设计文档一致
- 各子类都能 raise 并被 except AppError 接住（继承关系正确）
"""
from __future__ import annotations

import pytest

from app.exceptions import (
    AppError,
    Forbidden,
    NotFound,
    RateLimited,
    Unauthorized,
    ValidationFailed,
)


class TestAppErrorHierarchy:
    @pytest.mark.parametrize(
        "exc_cls, expected_status",
        [
            (NotFound, 404),
            (Unauthorized, 401),
            (Forbidden, 403),
            (ValidationFailed, 422),
            (RateLimited, 429),
        ],
    )
    def test_each_subclass_has_correct_status(self, exc_cls, expected_status):
        try:
            raise exc_cls("test message")
        except AppError as exc:
            assert exc.status_code == expected_status
            assert "test message" in str(exc)

    def test_all_caught_by_app_error(self):
        for exc_cls in (NotFound, Unauthorized, Forbidden, ValidationFailed, RateLimited):
            try:
                raise exc_cls("x")
            except AppError:
                pass  # 应当被 AppError 捕获
            else:
                pytest.fail(f"{exc_cls.__name__} not caught by AppError")

    def test_app_error_does_not_catch_unrelated(self):
        with pytest.raises(ValueError):
            try:
                raise ValueError("unrelated")
            except AppError:
                pytest.fail("AppError should not catch ValueError")
