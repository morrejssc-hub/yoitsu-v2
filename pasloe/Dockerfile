FROM python:3.14-slim

WORKDIR /app

# Install uv for fast dependency installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy the workspace packages needed at runtime
COPY contracts/ /workspace/contracts/
COPY pasloe/ /workspace/pasloe/

# Install pasloe and its dependencies (including the local contracts package)
RUN uv pip install --system --no-cache \
    /workspace/contracts \
    /workspace/pasloe

EXPOSE 8080

CMD ["uvicorn", "pasloe.app:app", "--host", "0.0.0.0", "--port", "8080"]
