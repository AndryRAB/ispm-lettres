FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Bibliothèques de WeasyPrint (Pango/HarfBuzz) et polices métriquement compatibles
# avec Times New Roman et Arial (rendu PDF fidèle au Word).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
      fonts-liberation fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

RUN useradd --uid 1000 --create-home lettres \
 && mkdir -p /app/data && chown -R lettres:lettres /app/data

COPY app ./app
COPY scripts ./scripts
# Les gabarits doivent rester modifiables depuis l'application (page Modèles).
COPY --chown=lettres:lettres modeles ./modeles
USER lettres

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/sante')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
