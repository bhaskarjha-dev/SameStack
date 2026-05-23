FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir uv==0.9.26

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY workloads ./workloads
COPY configs ./configs
COPY contracts ./contracts
RUN uv sync --frozen --no-dev

FROM python:3.13-slim AS runtime

RUN groupadd -g 10001 samestack && useradd -u 10001 -g samestack -s /usr/sbin/nologin -m samestack

WORKDIR /app
COPY --from=builder --chown=10001:10001 /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PORT="8001" \
    PYTHONUNBUFFERED="1"

USER 10001:10001
EXPOSE 8001

CMD ["sh", "-c", "python -m workloads.dutybound_ref.cli serve"]
