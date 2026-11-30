FROM python:3.12-slim
WORKDIR /app
COPY model.py policy.py storage.py service.py server.py ./
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
CMD ["python", "server.py"]
