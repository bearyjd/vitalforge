FROM python:3.12-slim

# Fixed ids so the host can give the token file to exactly this user.
RUN groupadd -r -g 10001 connector && useradd -r -u 10001 -g connector -d /app connector

WORKDIR /app

COPY vitalforge_connector/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Only this service: no shared/ package, so no database or Garmin code in the image.
COPY vitalforge_connector/*.py /app/vitalforge_connector/

ENV PYTHONDONTWRITEBYTECODE=1

USER 10001:10001

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8087/health', timeout=4)"]

CMD ["uvicorn", "--factory", "vitalforge_connector.app:create_app", "--host", "0.0.0.0", "--port", "8087", "--no-proxy-headers", "--no-access-log", "--no-server-header"]
