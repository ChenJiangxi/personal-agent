# 「算一算」的一次性容器（CODE_SANDBOX=docker）。
#   docker build -t personal-agent-sandbox:latest server/sandbox
# 运行时服务端会加上：--network none --read-only --cap-drop ALL --user 65534 --memory --pids-limit
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy pandas matplotlib openpyxl pillow python-docx
# 先建好 matplotlib 的字体缓存：容器根目录只读，运行时建不了
ENV MPLCONFIGDIR=/opt/mpl
RUN mkdir -p /opt/mpl && python -c "import matplotlib.pyplot as plt; plt.figure()" && chmod -R a+rX /opt/mpl
WORKDIR /work
