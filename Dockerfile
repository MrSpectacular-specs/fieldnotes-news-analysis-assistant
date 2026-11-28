FROM node:22-alpine AS frontend-build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.ts tsconfig.json ./
COPY src ./src
COPY public ./public
ENV VITE_API_BASE_URL=""
RUN npm run build

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/news-analysis-assistant/src \
    FRONTEND_DIST_DIR=/app/news-analysis-assistant/dist \
    NEWS_ANALYSIS_DATABASE_URL=sqlite:////data/news_analysis.db

WORKDIR /app/news-analysis-assistant

COPY news-analysis-assistant/pyproject.toml news-analysis-assistant/alembic.ini ./
COPY news-analysis-assistant/alembic ./alembic
COPY news-analysis-assistant/config ./config
COPY news-analysis-assistant/src ./src
COPY --from=frontend-build /app/dist ./dist

RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 --create-home fieldnotes \
    && mkdir -p /data \
    && chown -R fieldnotes:fieldnotes /app /data

USER fieldnotes
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:' + __import__('os').getenv('PORT', '8000') + '/health', timeout=3)" || exit 1

CMD ["sh", "-c", "uvicorn news_analysis.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
