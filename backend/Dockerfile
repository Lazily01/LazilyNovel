# 懒人写作 后端容器化
# ─────────────────────────────────────────────────────
# 多阶段构建：builder 装依赖（含 cryptography 等需要编译的轮子），
# runtime 只带 .venv 和源码，最终镜像更小（缩 ~300MB）。
#
# 设计权衡：
# - 用 python 3.12-slim（不是 alpine：Python 在 alpine 上 wheels 兼容性差）
# - 起容器时 CMD 先跑 alembic upgrade head 再起 uvicorn（单实例部署约定）
# - sentence-transformers ~2GB 模型不打包到镜像里，运行时按 EMBEDDING_PROVIDER 选择
# - manga_outputs/ 通过 volume 挂载到宿主机 / S3，不写镜像层
# ─────────────────────────────────────────────────────

# ─── Market scraper dependencies ────────────────────────
FROM node:26-bookworm-slim AS scraper
WORKDIR /runtime-tools
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts

# ─── Builder ────────────────────────────────────────────
FROM python:3.12-slim AS builder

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

COPY requirements.txt security-constraints.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

# ─── Runtime ────────────────────────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# runtime 仅带运行时必备：libpq + curl（healthcheck 用）
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpq5 \
        curl \
        chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 lazily

# 从 builder 拷贝预装好的 venv
COPY --from=builder /opt/venv /opt/venv
COPY --from=scraper /usr/local/bin/node /usr/local/bin/node
COPY --from=scraper /runtime-tools/node_modules /app/node_modules
ENV PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium

WORKDIR /app
# 显式列出运行所需源码（配合 .dockerignore 双保险，开发残渣不进镜像）：
# - app/            主应用包
# - alembic/ + alembic.ini   启动期迁移（CMD 里 alembic upgrade head）
# - main.py         兼容入口（docker run 覆盖 CMD 直接跑 python main.py 时用）
# - analysis_engine/ 作品分析引擎（app 通过 sys.path 把它作为 `src` 包父目录导入，
#                     见 app/main.py 的 sys.path.insert，必须整目录保留）
# - scripts/qimao_scrape.mjs  市场抓取的运行时子进程脚本（market_service.py 按路径调用）
COPY --chown=lazily:lazily app/ ./app/
COPY --chown=lazily:lazily shared/ ./shared/
COPY --chown=lazily:lazily alembic/ ./alembic/
COPY --chown=lazily:lazily alembic.ini ./alembic.ini
COPY --chown=lazily:lazily main.py ./main.py
COPY --chown=lazily:lazily analysis_engine/ ./analysis_engine/
COPY --chown=lazily:lazily scripts/qimao_scrape.mjs ./scripts/qimao_scrape.mjs
COPY --chown=lazily:lazily scripts/fetch_via_browser.mjs ./scripts/fetch_via_browser.mjs

# 运行时可写目录（镜像内预建并归属 lazily 用户；compose 的 manga_outputs
# 命名卷首次挂载也会继承这里的属主，避免 root 属主导致写失败）：
# - var/            market 缓存等运行时文件（app/services/market_service.py）
# - manga_outputs/  本地存储根（storage_local_root 默认 <backend>/manga_outputs）
RUN mkdir -p /app/var /app/manga_outputs /app/.tasks \
    && chown -R lazily:lazily /app/var /app/manga_outputs /app/.tasks

USER lazily

EXPOSE 8000

# 容器内健康检查（docker-compose 那一层也有，但镜像自带一份更友好）
# 用 /readyz（含 DB/storage 检查）；应用层 /healthz 仅表示进程存活
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/readyz || exit 1

# 默认 entry：启动期跑 alembic upgrade，再起 uvicorn
# 用 sh -c 而非 ENTRYPOINT，方便 docker run 时直接覆盖 CMD 跑别的（如 pytest）
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
