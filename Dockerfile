FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY tinylabrat ./tinylabrat
RUN pip install --no-cache-dir . && useradd --create-home app
COPY alembic.ini ./
COPY migrations ./migrations
USER app
EXPOSE 8000
CMD ["uvicorn", "tinylabrat.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
