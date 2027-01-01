# 微羽：单容器（后端 API + 静态网页）。构建上下文为仓库根目录。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    WEIYU_STATIC_DIR=/app/web

# OpenCV（mediapipe 依赖的 opencv-contrib-python）需要 libGL 和 glib
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY weiyu ./weiyu
# mediapipe 声明依赖了 jax/jaxlib/scipy（约 500 MB），但姿态估计用不到，装完即删，
# 镜像体积减半，也更省镜像仓库的免费存储额度
RUN pip install . \
 && pip uninstall -y jax jaxlib scipy ml_dtypes opt_einsum
COPY web ./web

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8080
# 单进程：同一时间只跑一个分析（CPU 密集），排队由应用内的锁处理
CMD exec uvicorn weiyu.server:app --host 0.0.0.0 --port ${PORT} --workers 1 --timeout-keep-alive 30
