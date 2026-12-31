ARG PYTHON_VERSION=3.12
FROM node:24-bookworm-slim AS workspace-build
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web web
COPY app/enterprise/static/briefing.js app/enterprise/static/session-controls.js app/enterprise/static/
COPY app/enterprise/static/studio/opening.js app/enterprise/static/studio/
RUN npm run build:workspace

FROM python:${PYTHON_VERSION}-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /app
COPY requirements.txt requirements.txt
COPY requirements-platform.txt requirements-platform.txt
COPY requirements-auth.txt requirements-auth.txt
COPY app/rag/requirements.txt app/rag/requirements.txt
COPY app/orchestration/router/requirements.txt app/orchestration/router/requirements.txt
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt -r requirements-platform.txt -r requirements-auth.txt \
    && pip check
COPY app app
COPY --from=workspace-build /build/web/dist web/dist
COPY scripts/check_workspace_assets.py scripts/check_workspace_assets.py
COPY migrations migrations
COPY alembic.ini alembic.ini
RUN useradd --uid 10001 --create-home retailops && mkdir /app/state && chown retailops:retailops /app/state
USER retailops
RUN python -m scripts.check_workspace_assets \
    && python -c "import openpyxl, psycopg; from app.main import app"
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
