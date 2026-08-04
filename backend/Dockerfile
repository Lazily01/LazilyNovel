# LazilyNovel 后端容器化
# ─────────────────────────────────────────────────────
# 多阶段构建：builder 装依赖（含 cryptography 等需要编译的轮子），
# runtime 只带 .venv 和源码，最终镜像更小（缩 ~300MB）。
#
# 设计权衡：
# - 用 python 3.12-slim（不是 alpine：Python 在 alpine 上 wheels 兼容性差）
# - 不在镜像里跑 alembic upgrade — 起容器时由入口脚本判断或 sidecar 跑
# - sentence-transformers ~2GB 模型不打包到镜像里，运行时按 EMBEDDING_PROVIDER 选择
# - manga_outputs/ 通过 volume 挂载到宿主机 / S3，不写镜像层
# ─────────────────────────────────────────────────────

# ─── Builder ────────────────────────────────────────────
FROM python:3.14-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 编译 cryptography / Pillow / psycopg2-binary 等需要的系统包
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

# ─── Runtime ────────────────────────────────────────────
FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# runtime 仅带运行时必备：libpq + curl（healthcheck 用）
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpq5 \
        curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 lazily

# 从 builder 拷贝预装好的 venv
COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=lazily:lazily . .

USER lazily

EXPOSE 8000

# 容器内健康检查（docker-compose 那一层也有，但镜像自带一份更友好）
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

# 默认 entry：启动期跑 alembic upgrade，再起 uvicorn
# 用 sh -c 而非 ENTRYPOINT，方便 docker run 时直接覆盖 CMD 跑别的（如 pytest）
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
