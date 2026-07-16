FROM python:3.12-slim@sha256:423ed6ab25b1921a477529254bfeeabf5855151dc2c3141699a1bfc852199fbf

ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1     PYTHONPATH=/app

WORKDIR /app

RUN addgroup --system --gid 10001 controlplane     && adduser --system --uid 10001 --ingroup controlplane --home /app controlplane

COPY requirements-runtime.lock ./
RUN pip install --no-cache-dir --upgrade pip     && pip install --no-cache-dir -r requirements-runtime.lock

COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY src ./src

USER controlplane
EXPOSE 8080

CMD ["uvicorn", "src.control_plane.app.main:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "30"]
