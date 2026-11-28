FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

EXPOSE 8000

# 启动时自动建表、初始化模拟时钟与种子账号
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
