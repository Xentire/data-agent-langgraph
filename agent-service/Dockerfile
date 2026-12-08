# 多阶段构建：builder 只负责装依赖，运行镜像不带编译工具链
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY app ./app
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install .

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

# 非 root 运行
RUN groupadd -r agent && useradd -r -g agent -u 10001 agent
WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY app ./app

USER 10001
EXPOSE 8090

# liveness 不查依赖，避免 Redis 抖动把好实例杀掉
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/healthz', timeout=2).status==200 else 1)"

# 单 worker 是刻意选择：
# run 的取消/心跳依赖进程内会话表，多 worker 会让 cancel 落到没有该会话的进程上。
# 横向扩展靠 K8s 多副本 + 会话粘性（Service sessionAffinity: ClientIP）。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--workers", "1", \
     "--timeout-keep-alive", "75", "--no-access-log"]
