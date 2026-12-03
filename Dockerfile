FROM python:3.11-slim

WORKDIR /app

# Install Russian Trusted Root CA certificate (MinTsifry) required for MAX API
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /usr/local/share/ca-certificates/russian_trusted_root_ca.crt \
       https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt \
    && update-ca-certificates

# Force requests/urllib3 to use the system CA bundle that now includes the Russian Trusted Root CA
ENV REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
# Ensure Python output is not buffered inside Docker
ENV PYTHONUNBUFFERED=1

COPY ./src/sendtask-bot-max.py .
RUN pip install --no-cache-dir requests flask
EXPOSE 8080
CMD python sendtask-bot-max.py
