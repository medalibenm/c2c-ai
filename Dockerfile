FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OUVRAGE_DATA_DIR=/app/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# build shared indexes + demo tenant at image build time (local embeddings; rebuilt automatically if the provider changes)
RUN EMBEDDINGS_PROVIDER=local python scripts/build_indexes.py
EXPOSE 8000
CMD ["sh", "-c", "uvicorn ouvrage.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
