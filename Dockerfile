# 产销一体智能平台 · 单厂私有化完整交付镜像（多阶段构建：Node 前端 + Python 3.12 非 root 后端）
FROM node:20-alpine AS ui-builder
WORKDIR /app/frontend
ARG NPM_REGISTRY=https://registry.npmmirror.com
COPY frontend/package*.json ./
RUN npm config set registry ${NPM_REGISTRY} && npm ci --silent
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 postgresql-client curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 appuser && useradd --system --uid 10001 --gid appuser --create-home appuser

COPY pyproject.toml ./
COPY backend/ ./backend/
RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} . "psycopg[binary,pool]"

COPY 数据/ ./数据/
COPY --from=ui-builder /app/frontend/dist ./frontend/dist
RUN mkdir -p /app/var && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=25s --retries=5 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--timeout-graceful-shutdown", "30"]
