# API, migration ve bütün worker'lar aynı imajı kullanır; komut farklıdır. Derleme bağlamı: repo kökü.
FROM python:3.13-slim AS build
WORKDIR /src
COPY services/api/requirements.lock .
RUN pip install --no-cache-dir --prefix=/install -r requirements.lock

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app SCHEMAS_DIR=/app/schemas MIGRATIONS_DIR=/app/database/migrations
RUN useradd --uid 10001 --no-create-home ailon && install -d -o 10001 -g 10001 /var/lib/ailon/files
COPY --from=build /install /usr/local
COPY services/api/ailon /app/ailon
COPY packages/schemas /app/schemas
COPY database /app/database
WORKDIR /app
USER 10001
EXPOSE 8000 9100
CMD ["uvicorn", "ailon.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-graceful-shutdown", "20"]
