# The product image (ticket 155): `data-agent web` with the IM extra, dbt for `dbt_execute`, and
# the docker CLI that starts each run's sandbox through the host's mounted socket. The sandbox's
# own image is sandbox-image/Dockerfile; deploy/docker-compose.yml builds both, and docs/deploy.md
# says how to run them. Build: `make image` (or `docker compose -f deploy/docker-compose.yml build`).

# --- The wheel, with its web UI -----------------------------------------------------------------
# hatch_build.py builds the UI into the wheel with pnpm, so this stage has Node; uv brings its own
# Python 3.12 to build with. No git here: the wheel's BUILD_COMMIT says `unknown`.
FROM node:22-bookworm-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.10.8 /uv /usr/local/bin/uv
ENV UV_PYTHON=3.12 \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0
# The pnpm web/package.json names (`packageManager`).
RUN corepack enable && corepack prepare pnpm@10.33.0 --activate

WORKDIR /src
# The UI's packages first, so a code change reuses this layer; the build hook sees node_modules
# and does not install again.
COPY web/package.json web/pnpm-lock.yaml web/
RUN pnpm --dir web install --frozen-lockfile
COPY . .
RUN uv build --wheel --out-dir /dist
# The runtime packages as uv.lock pins them, with the IM extra (Slack, Telegram, Discord, and
# slack_sdk for Sign in with Slack); and every locked version, to hold dbt's dependencies to it.
RUN uv export --frozen --no-dev --extra im --no-emit-project --no-hashes -o /dist/requirements.txt \
    && uv export --frozen --all-extras --no-emit-project --no-hashes -o /dist/constraints.txt

# --- The product image --------------------------------------------------------------------------
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.10.8 /uv /usr/local/bin/uv
# DockerSandbox runs `docker` (src/data_agent/sandbox.py); the client negotiates the API version
# with the host's daemon.
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
# A git value in the config (`git+https://…`, ticket 154) is pulled with `git` at start and on
# every `[server].refresh`; the base image's ca-certificates verify the https remote.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV PATH=/opt/venv/bin:$PATH \
    UV_LINK_MODE=copy
# dbt runs on data-agent's side (`dbt_execute`); pyproject.toml has it in the dev group only
# ("an installed agent uses the environment's dbt"), so the constraints give uv.lock's versions.
RUN --mount=from=build,source=/dist,target=/dist \
    uv venv /opt/venv --python /usr/local/bin/python3 \
    && uv pip install --no-cache --python /opt/venv/bin/python \
        -r /dist/requirements.txt -c /dist/constraints.txt \
        dbt-core dbt-duckdb dbt-postgres \
    && uv pip install --no-cache --python /opt/venv/bin/python --no-deps /dist/*.whl
# A wheel built without pnpm only warns (hatch_build.py); this image must serve the page.
RUN python -c "import data_agent.web, pathlib, sys; \
ui = pathlib.Path(data_agent.web.__file__).parent / 'static' / 'index.html'; \
sys.exit(0 if ui.is_file() else 'the wheel has no web UI: pnpm was not found when it was built')"

# Not root: a sandbox runs as data-agent's user (`docker run --user`), and a root sandbox could
# change its copy of the Skills (decisions.md "主会话定" 14). The Claude Code CLI and the value
# dictionaries' cache write under HOME.
RUN useradd --uid 10001 --user-group --create-home --home-dir /home/data-agent data-agent
USER 10001:10001
ENV HOME=/home/data-agent
WORKDIR /home/data-agent

EXPOSE 8765
# The config file is DATA_AGENT_CONFIG's (deploy/docker-compose.yml).
CMD ["data-agent", "web"]
