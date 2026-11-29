# ============ 构建阶段 ============
FROM python:3.12-slim AS builder

WORKDIR /app

# 仅安装编译依赖（gcc 仅在构建期需要，最终镜像不含）
RUN apt-get update && apt-get install -y --no-install-recommends gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# ============ 最终镜像 ============
FROM python:3.12-slim

WORKDIR /app

# 从 builder 阶段复制已安装的依赖（含编译产物）
COPY --from=builder /root/.local /root/.local

# 创建非 root 用户
RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && chown -R appuser:appuser /app

# 复制应用代码（受 .dockerignore 约束，已排除 .git/venv/data/models 等）
COPY . .

USER appuser

# 暴露端口
EXPOSE 8000

# 环境变量
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/root/.local
ENV PATH=/root/.local/bin:$PATH
ENV API_HOST=0.0.0.0
ENV API_PORT=8000

# 健康检查
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# 启动命令（与现有部署入口一致）
CMD ["python", "src/ai/api.py"]
