# The module service (service.py), built on the module's Pi by pi.py service.
FROM python:3.13-slim
RUN pip install --no-cache-dir "fastapi==0.141.*" "uvicorn==0.56.*" "httpx==0.28.*" "asyncua==2.0.*" "zeroconf==0.154.*"
WORKDIR /app
COPY service.py .
CMD ["uvicorn", "service:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
