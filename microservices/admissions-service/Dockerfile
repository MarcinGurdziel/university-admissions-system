# Obraz produkcyjny mikroserwisu pk-admissions-core (Django + PostgreSQL client + użytkownik bez uprawnień root).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    PK_DATA_DIR=/data \
    PK_DOCUMENTS_PATH=/data/documents

RUN apt-get update && apt-get install -y --no-install-recommends \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY microservices/admissions-service/requirements.txt ./requirements-web.txt
RUN pip install --no-cache-dir -r requirements-web.txt

COPY manage.py backups.py portable.py networking.py ./
COPY admissions ./admissions
COPY server ./server
COPY web ./web
COPY assets ./assets
COPY microservices/admissions-service/VERSION ./SERVICE_VERSION
COPY microservices/admissions-service/entrypoint.sh /entrypoint.sh

# Normalizacja końca linii skryptu startowego, zbiórka plików statycznych i przełączenie na konto appuser.
RUN sed -i 's/\r$//' /entrypoint.sh \
    && chmod +x /entrypoint.sh \
    && PK_SECRET_KEY=build-only-collectstatic python manage.py collectstatic --noinput \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /data/documents /data/editorial_media /data/backups \
    && chown -R appuser:appuser /data /app/staticfiles

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --start-period=25s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

ENTRYPOINT ["/entrypoint.sh"]
