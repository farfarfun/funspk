FROM python:3.12-slim

WORKDIR /app
COPY server.py build_clouddrive2.py ./
RUN mkdir -p /app/dist /app/cache

ENV HOST=0.0.0.0 \
    PORT=8765 \
    SPK_DIR=/app/dist

EXPOSE 8765

CMD ["python3", "server.py"]
