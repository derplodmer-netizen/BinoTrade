# Single Railway service: builds the Mini App and serves it from the backend (same domain as the API).
# Railway: service Settings -> Root Directory must be EMPTY (repository root) to use this file.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci || npm install
COPY frontend/ .
ENV VITE_API_URL=""
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 STATIC_DIR=/app/static
WORKDIR /app
RUN useradd --create-home --uid 10001 app
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/alembic.ini .
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY backend/start.sh .
COPY --from=web /web/dist ./static
RUN chmod +x start.sh && chown -R app:app /app
USER app
EXPOSE 8080
CMD ["./start.sh"]
