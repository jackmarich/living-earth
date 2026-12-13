# One image for collectors, writer, analytics and api; the compose file picks the command.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Dependencies first (cached until pyproject.toml or constraints.txt changes),
# pinned to the versions in constraints.txt (scripts/freeze_constraints.py).
COPY pyproject.toml constraints.txt ./
RUN python - <<'PY' > /tmp/requirements.txt
import tomllib
print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"]))
PY
RUN pip install -r /tmp/requirements.txt -c constraints.txt

# Source runs from /app (writer/migrate.py reads infra/db/migrations relative to it).
COPY shared ./shared
COPY collectors ./collectors
COPY writer ./writer
COPY api ./api
COPY analytics ./analytics
# Operator tools, e.g. `docker compose ... exec api python scripts/gap_report.py`.
COPY scripts ./scripts
COPY infra/db ./infra/db
ENV PYTHONPATH=/app

RUN useradd --system --uid 10001 app
USER app
