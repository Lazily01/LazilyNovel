"""
统一异常体系（app 层 re-export 薄壳）。

物理定义已下沉到 shared/exceptions.py：分析引擎 analysis_engine/** 禁止
import app.*（架构红线，CI 有 grep 门禁），但又需要抛与主应用完全相同的语义
异常。因此 AppError 族现在只有一个物理定义位置 —— shared.exceptions —— 本文件
与 analysis_engine 都从这里取同一个类对象。

保留本文件是为了让既有 `from app.exceptions import NotFound` 等消费方零改动；
由于是直接 `import` 共享对象（非复制），app.main 的 isinstance handler 对引擎
抛出的异常依然成立。

新增异常类请改 shared/exceptions.py，不要在这里重复定义。
"""
from shared.exceptions import (  # noqa: F401  re-export 物理定义
    AppError,
    BadRequest,
    Unauthorized,
    Forbidden,
    NotFound,
    Conflict,
    PayloadTooLarge,
    UnsupportedMediaType,
    RateLimited,
    ValidationFailed,
    UpstreamError,
    StorageError,
    MissingApiKey,
    QuotaExceeded,
    ChapterContentLocked,
)
from shared.exceptions import *  # noqa: F401, F403  兜底导出其余 pubic 名字
