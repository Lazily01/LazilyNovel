"""Analysis service package.

Public surface mirrors the former analysis_service.py module.
"""

from .connection import manager
from .service import AnalysisService
from .singleton import get_analysis_service, refresh_service_clients

__all__ = [
    "AnalysisService",
    "manager",
    "get_analysis_service",
    "refresh_service_clients",
]
