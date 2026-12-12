# 采集端需要真浏览器，直接用官方 Playwright 镜像，省掉装依赖的折腾
FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -r requirements.txt && playwright install chromium --with-deps

COPY . .
EXPOSE 8787
CMD ["python3", "app/main.py", "--port", "8787"]
