FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY hydra_scalp ./hydra_scalp
COPY apps ./apps
COPY configs ./configs
COPY .env.example ./.env.example

RUN pip install --no-cache-dir -e .

CMD ["python", "-m", "apps.trader.main", "--config", "configs/config.example.yaml"]
