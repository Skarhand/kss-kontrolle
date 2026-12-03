FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    KSS_DB=/data/kss.db

WORKDIR /app
# LibreOffice (nur Tabellen, ohne Oberfläche) wandelt den Excel-Bericht in PDF um.
# Liberation = Arial-kompatibel, DejaVu enthält die Stern-Zeichen.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-calc-nogui fonts-liberation fonts-dejavu-core \
    && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY VERSION server.py auth.py bericht.py sicherung.py ./
COPY static ./static

# Ohne Root laufen; /data gehört dem App-Benutzer, damit das Volume beschreibbar ist
RUN useradd --uid 1000 --create-home kss \
    && mkdir -p /data \
    && chown kss:kss /data
USER kss

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)"

CMD ["python", "server.py", "--host", "0.0.0.0", "--port", "8080"]
