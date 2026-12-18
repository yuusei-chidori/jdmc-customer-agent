FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[dev]"

COPY agent ./agent
COPY data ./data
COPY eval ./eval
COPY improvement ./improvement
COPY tests ./tests

ENTRYPOINT ["python", "-m", "jdmc_customer_agent.cli.main"]
CMD ["agent"]
