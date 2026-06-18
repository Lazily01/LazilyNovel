"""
向后兼容入口：旧 main.py 仍可被 start.command 调用，但实际跑的是 app.main。
PR1 之后建议直接用 `python -m app.main` 或 `uvicorn app.main:app`。
"""
from app.main import app  # noqa: F401  re-export FastAPI app

if __name__ == "__main__":
    import os
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "true").lower() == "true",
    )
