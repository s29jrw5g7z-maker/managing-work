# Core Desk on Railway (or any Docker host). Paper mode unless LIVE_TRADING=true.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY main.py ./
COPY desk ./desk
COPY config ./config
RUN mkdir -p /app/data
CMD ["python", "main.py", "run", "--dashboard"]
