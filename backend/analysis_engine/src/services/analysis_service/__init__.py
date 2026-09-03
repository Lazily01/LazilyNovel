"""Analysis service package.

Public surface mirrors the former analysis_service.py module.
"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from .connection import manager
from .service import AnalysisService
from .singleton import get_analysis_service, refresh_service_clients

__all__ = [
    "AnalysisService",
    "manager",
    "get_analysis_service",
    "refresh_service_clients",
]
