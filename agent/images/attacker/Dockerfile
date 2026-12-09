FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl iputils-ping netcat-openbsd dnsutils ca-certificates \
 && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir requests==2.32.3
CMD ["sleep", "infinity"]
