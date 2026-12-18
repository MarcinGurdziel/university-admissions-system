# Obraz produkcyjny mikroserwisu pk-web-client (bez dostępu do DB; uruchamiany jako appuser pod Gunicorn).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8001

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY VERSION app.py wsgi.py ./
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8001
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/client/health', timeout=3)"

CMD ["sh", "-c", "gunicorn wsgi:application --bind 0.0.0.0:${PORT} --workers 1 --threads 6 --timeout 60"]
