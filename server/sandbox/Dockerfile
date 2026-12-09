# 「算一算」的一次性容器（CODE_SANDBOX=docker）。
#   docker build -t personal-agent-sandbox:latest server/sandbox
# 运行时服务端会加上：--network none --read-only --cap-drop ALL --user 65534 --memory --pids-limit
# 镜像和库都锁版本：同一份 Dockerfile 隔几个月重建，结果也一样（库版本按 2026-11-30 可用的解析）
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.5.5 pandas==3.1.2 matplotlib==3.11.2 openpyxl==3.1.5 \
    pillow==13.0.0 python-docx==1.2.0
# 先建好 matplotlib 的字体缓存：容器根目录只读，运行时建不了
ENV MPLCONFIGDIR=/opt/mpl
RUN mkdir -p /opt/mpl && python -c "import matplotlib.pyplot as plt; plt.figure()" && chmod -R a+rX /opt/mpl
WORKDIR /work
