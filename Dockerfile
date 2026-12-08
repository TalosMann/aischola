FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
COPY core ./core
COPY rag ./rag
COPY cograg ./cograg
COPY hyperrag ./hyperrag
COPY sessions ./sessions
COPY delivery ./delivery
COPY pedagogy ./pedagogy
COPY ingestion ./ingestion
COPY lessons ./lessons
COPY chat ./chat
COPY assessment ./assessment
COPY experiments ./experiments
COPY db ./db
COPY api ./api
COPY frontend ./frontend
COPY alembic ./alembic
COPY alembic.ini config.yaml ./

RUN pip install --no-cache-dir --timeout 120 --retries 5 .

EXPOSE 8000
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
