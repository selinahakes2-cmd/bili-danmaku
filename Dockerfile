# B 站弹幕采集 —— 应用镜像
# 目的：换台机器不用再折腾 WSL / MySQL，一条 docker compose up 就能跑起来。
FROM python:3.13-slim

# jieba 分词是纯 Python，无需编译；这里只用 apt 装时区与证书
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 先只拷依赖清单，利用 layer 缓存：改代码不用重装依赖
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 容器里必须监听 0.0.0.0，否则宿主机访问不到
ENV BILI_HOST=0.0.0.0 \
    BILI_PORT=5000

EXPOSE 5000

# 用 python 直接起，不走 gunicorn：app.py 里自带后台轮询线程，
# 多 worker 会让每支视频被重复抓一遍（见 README 第 1 节"三条设计决定"）。
CMD ["python", "app.py"]
