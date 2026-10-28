# 懒人写作 前端容器化
# ─────────────────────────────────────────────────────
# 多阶段构建：node 编译 → nginx 静态托管。
# 最终镜像 ~30MB（nginx:alpine 基础 + dist 静态资源）。
# ─────────────────────────────────────────────────────

# ─── Build ──────────────────────────────────────────────
FROM node:22-alpine AS build

WORKDIR /app

# 依赖层：仅当 lock 改了才重装
COPY package*.json ./
RUN npm install --global npm@11.21.1 && npm ci --no-audit --no-fund

COPY . .

# Vite 在 build 时会读 import.meta.env.VITE_*
# 默认指向相对路径 /api，由 nginx 反代到 backend
ARG VITE_API_BASE=/api
ENV VITE_API_BASE=${VITE_API_BASE}

RUN npm run build

# ─── Runtime ────────────────────────────────────────────
FROM nginx:1.27-alpine AS runtime

# 自定义 nginx 配置：SPA fallback + /api 反代
COPY nginx.conf /etc/nginx/conf.d/default.conf

# 拷贝构建产物
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --quiet --tries=1 --spider http://127.0.0.1:80/ || exit 1

CMD ["nginx", "-g", "daemon off;"]
