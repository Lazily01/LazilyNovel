"""核心分析能力缺失时，readiness 不能宣称整站可用。"""

from fastapi.testclient import TestClient

from app.core.database import Base, engine
from app.main import app
import app.main as main_module


def test_readyz_reports_all_core_checks_when_ready():
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json()["checks"] == {"db": True, "storage": True, "analysis": True}


def test_readyz_fails_when_analysis_routes_did_not_mount(monkeypatch):
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as client:
        monkeypatch.setattr(main_module, "ANALYSIS_ROUTES_READY", False, raising=False)
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json()["checks"]["analysis"] is False


def test_readyz_fails_when_analysis_startup_failed(monkeypatch):
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as client:
        monkeypatch.setattr(app.state, "analysis_initialized", False, raising=False)
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json()["checks"]["analysis"] is False
