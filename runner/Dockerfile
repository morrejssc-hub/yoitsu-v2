FROM python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    openssh-client \
    libgit2-dev \
    pkg-config \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy workspace packages
COPY contracts/ /app/contracts/
COPY runner/ /app/runner/

# Remove workspace references from pyproject.toml (not valid in container)
RUN sed -i '/\[tool.uv.sources\]/,+1d' /app/runner/pyproject.toml

# Install contracts first, then runner (no workspace resolution needed)
RUN cd /app && uv pip install --system ./contracts && uv pip install --system ./runner

# Runner is invoked by Trenni via volume mounts and environment
ENTRYPOINT ["runner"]