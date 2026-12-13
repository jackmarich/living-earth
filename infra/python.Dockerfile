# One image for collectors, writer and api; the compose file picks the command.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Dependencies first (cached until pyproject.toml changes).
COPY pyproject.toml ./
RUN python - <<'PY' > /tmp/requirements.txt
import tomllib
print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"]))
PY
RUN pip install -r /tmp/requirements.txt

# Source runs from /app (writer/migrate.py reads infra/db/migrations relative to it).
COPY shared ./shared
COPY collectors ./collectors
COPY writer ./writer
COPY api ./api
COPY infra/db ./infra/db
ENV PYTHONPATH=/app

RUN useradd --system --uid 10001 app
USER app
