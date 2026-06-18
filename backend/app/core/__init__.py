"""核心层：配置、数据库、日志、存储、安全。

业务代码统一从此处导入，禁止跨层访问内部细节。
"""
from app.core.config import BACKEND_DIR, get_settings, settings
from app.core.database import Base, SessionLocal, engine, get_db
from app.core.logging import get_logger, setup_logging
from app.core.storage import LocalStorage, StorageBackend, storage

__all__ = [
    "BACKEND_DIR",
    "Base",
    "LocalStorage",
    "SessionLocal",
    "StorageBackend",
    "engine",
    "get_db",
    "get_logger",
    "get_settings",
    "settings",
    "setup_logging",
    "storage",
]
