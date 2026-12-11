# Build context: repository root
# Built via: gcloud builds submit --config data_pipeline/cloudbuild.yaml .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_DIR=/app/db

WORKDIR /app

# Install runtime dependencies strictly needed for AlloyDB Express COPY BINARY loader (no local caches copied!)
RUN pip install --no-cache-dir \
      "google-cloud-storage>=2.18.0" \
      "google-cloud-alloydb-connector[psycopg]>=1.14.0" \
      "psycopg[binary]>=3.2.0" \
      "pgvector>=0.3.6" \
      "pyarrow>=18.0.0" \
      "numpy>=1.26.0"

# Copy SQL DDL/grants/seeds and Python bulk loader
COPY db/ /app/db/
COPY data_pipeline/load_alloydb.py /app/load_alloydb.py

ENTRYPOINT ["python", "/app/load_alloydb.py"]
