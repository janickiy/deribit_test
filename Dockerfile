FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends redis-server \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 app

WORKDIR /app
COPY pyproject.toml ./
COPY deribit_service ./deribit_service
RUN python -m pip install --no-cache-dir . 'supervisor>=4.2.5,<5'

COPY docker/supervisord.conf /etc/deribit-supervisord.conf
COPY docker/entrypoint.sh /usr/local/bin/deribit-entrypoint
RUN chmod +x /usr/local/bin/deribit-entrypoint

USER app
EXPOSE 8000
ENTRYPOINT ["deribit-entrypoint"]
