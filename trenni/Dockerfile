FROM python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    podman \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy workspace packages
COPY contracts/ /app/contracts/
COPY trenni/ /app/trenni/

# Remove workspace references from pyproject.toml (not valid in container)
RUN sed -i '/\[tool.uv.sources\]/,+1d' /app/trenni/pyproject.toml && \
    sed -i '/\[tool.uv.sources\]/,+1d' /app/coordinator/pyproject.toml 2>/dev/null || true

# Install contracts first, then trenni (no workspace resolution needed)
RUN cd /app && uv pip install --system ./contracts && uv pip install --system ./trenni

ENTRYPOINT ["trenni"]
