# Obraz produkcyjny mikroserwisu pk-api-gateway (brama WSGI Gunicorn uruchamiana jako nieuprzywilejowany appuser).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY VERSION app.py wsgi.py ./
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/gateway/metrics', timeout=3)"

CMD ["sh", "-c", "gunicorn wsgi:application --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 60"]
