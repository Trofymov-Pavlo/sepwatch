FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra ml --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra ml
ARG WITH_POSTGRES=false
RUN if [ "$WITH_POSTGRES" = true ]; then uv pip install "psycopg[binary]==3.2.13"; fi

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /app/.venv ./.venv
COPY src ./src
COPY data/sample ./data/sample
ENV SEPWATCH_MODE=replay \
    SEPWATCH_REPLAY_PATH=data/sample \
    SEPWATCH_REPLAY_SPEED=10 \
    SEPWATCH_MODEL_DIR=/app/models
EXPOSE 8000
CMD ["/app/.venv/bin/sepwatch", "serve", "--host", "0.0.0.0", "--port", "8000"]
