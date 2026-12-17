FROM python:3.11-slim
RUN pip install --no-cache-dir waitress==3.0.2
WORKDIR /bridge
COPY server.py install.py ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp CODEX_HOME=/auth PATH="/tools:${PATH}"
USER 10001:10001
CMD ["python", "server.py"]
