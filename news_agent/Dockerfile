FROM python:3.11-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY config.example.yaml ./config.yaml
COPY migrations ./migrations
RUN pip install --no-cache-dir .

ENTRYPOINT ["python", "-m", "news_agent"]
CMD ["--config", "config.yaml", "--mock-llm"]
