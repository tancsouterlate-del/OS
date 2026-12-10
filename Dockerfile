FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements-runtime.lock ./
RUN pip install --no-cache-dir -r requirements-runtime.lock
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps .
COPY config ./config
COPY assets ./assets
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy ./deploy
RUN mkdir -p /app/data
CMD ["python", "deploy/start.py"]
