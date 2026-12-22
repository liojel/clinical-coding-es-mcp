FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv/actor

RUN groupadd --system actoruser && useradd --system --gid actoruser --home-dir /srv/actor actoruser

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY proxy_actor.py ./
RUN chown -R actoruser:actoruser /srv/actor

USER actoruser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn proxy_actor:app --host 0.0.0.0 --port ${ACTOR_WEB_SERVER_PORT:-8000}"]
