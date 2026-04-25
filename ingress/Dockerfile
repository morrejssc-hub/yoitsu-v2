FROM python:3.14-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY contracts/ /workspace/contracts/
COPY ingress/ /workspace/ingress/

RUN sed -i '/\[tool.uv.sources\]/,+1d' /workspace/ingress/pyproject.toml

RUN uv pip install --system --no-cache \
    /workspace/contracts \
    /workspace/ingress

EXPOSE 8090

CMD ["uvicorn", "ingress.app:app", "--host", "0.0.0.0", "--port", "8090"]
