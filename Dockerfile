# Imagen única para la API y la UI: cambia solo el comando (ver docker-compose.yml).
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Primero las dependencias: la capa se reutiliza mientras requirements.txt no cambie.
COPY requirements.txt .
RUN pip install -r requirements.txt

# skills/ va junto a src/: prompt.py la busca en la raíz del repo.
COPY src ./src
COPY skills ./skills
COPY ui ./ui

RUN useradd --create-home app && mkdir -p data artifacts && chown app:app data artifacts
USER app

EXPOSE 8000 8501

# Por defecto, la API. La UI usa la misma imagen con otro comando.
CMD ["uvicorn", "triage_agent.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
