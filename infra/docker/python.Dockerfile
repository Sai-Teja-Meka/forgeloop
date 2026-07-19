# The shared API + worker image. Both services run from this one image with
# different commands (see docker-compose.prod.yml): the API serves uvicorn,
# the worker runs arq. Build context is the repo root.
#
# The fastembed model is BAKED at build time (amendment 1): production must
# never pay a ~130 MB cold-start download on first query. The bake writes into
# the build user's HOME cache, and runtime uses the same HOME, so it is a pure
# cache hit with no network.
#
# No TLS-workaround flags (--system-certs etc.) appear here by design: this
# image must build in any environment with normal PyPI/HuggingFace TLS.
FROM python:3.12-slim AS base

# uv, pinned by digest-free tag from the official distroless image.
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

# onnxruntime (fastembed's backend) needs libgomp at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

# Non-root runtime user with a stable HOME — the model cache lives under it,
# baked into the image layer and found again at runtime.
RUN useradd --create-home --uid 10001 app
ENV HOME=/home/app \
    HF_HOME=/home/app/.cache/huggingface \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# Workspace manifests + sources. uv's workspace build needs the member
# packages present to install them editable.
COPY pyproject.toml uv.lock ./
COPY apps/api/ apps/api/
COPY apps/worker/ apps/worker/

# Install both workspace packages (api + worker) without dev extras, frozen to
# the committed lockfile.
RUN uv sync --frozen --no-dev --all-packages

# Bake the embedding weights (runs the real adapter code path as the app user
# so the cache lands under its HOME).
RUN chown -R app:app /app /home/app
USER app
RUN python -c "from app.adapters.embedder import _model; _model()"

# Deploy stamp, last so it never busts the dependency/model layers. Overridable
# at build (Fly: --build-arg) or at runtime (compose: environment passthrough).
ARG FORGELOOP_GIT_SHA=unknown
ENV FORGELOOP_GIT_SHA=$FORGELOOP_GIT_SHA

# Default command is the API; the worker service overrides it in compose.
WORKDIR /app/apps/api
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
