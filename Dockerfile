FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1     PYTHONPATH=/app

WORKDIR /app

RUN addgroup --system controlplane     && adduser --system --ingroup controlplane --home /app controlplane

COPY requirements-runtime.txt ./
RUN pip install --no-cache-dir --upgrade pip     && pip install --no-cache-dir -r requirements-runtime.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY scripts ./scripts
COPY src ./src

USER controlplane
EXPOSE 8080

CMD ["uvicorn", "src.control_plane.app.main:app", "--host", "0.0.0.0", "--port", "8080"]
