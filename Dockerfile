FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .
# service-account.json is NOT copied into the image — inject it at deploy
# time via a secret file or the GSC_SERVICE_ACCOUNT_FILE env var pointing
# to a mounted secret, so your key never lives in the image/registry.

EXPOSE 8000

# --port and --host default to $PORT (8000) and 0.0.0.0, so hosts that
# assign a port at runtime (Render, Railway, Fly) work without changes.
CMD ["python", "server.py", "--http"]
