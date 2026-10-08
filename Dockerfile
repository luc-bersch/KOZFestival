FROM python:3.13-slim@sha256:9d2e5553305c7c7b0097999bb17187c69b921ccd6bc9d40e4bb5ebe652c00285 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN addgroup --system --gid 10001 app && \
    adduser --system --uid 10001 --ingroup app app
WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

# De broncode blijft eigendom van root en is voor de applicatiegebruiker alleen
# leesbaar. Zo kan een fout in de applicatie haar eigen code of de verzamelde
# statische bestanden niet overschrijven.
COPY . .
RUN mkdir -p /app/staticfiles && \
    python scripts/fetch_sepa_schemas.py /app/uren/schemas && \
    DJANGO_SECRET_KEY=collect-static-only NFC_MASTER_KEY=0000000000000000000000000000000000000000000000000000000000000000 \
    python manage.py collectstatic --noinput --clear && \
    chown -R root:root /app && \
    chmod -R a-w /app

USER app
EXPOSE 8000
CMD ["gunicorn", "feestbouwers.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--logger-class", "feestbouwers.request_logging.RouteLogger", "--access-logfile", "-", "--error-logfile", "-", "--no-control-socket"]
