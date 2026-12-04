FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FINDER_DATA=/app/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m -u 10001 finder
COPY . .
RUN mkdir -p /app/data && chown -R finder:finder /app/data && chmod 700 /app/data
USER finder
VOLUME ["/app/data"]
CMD ["python","main.py"]
