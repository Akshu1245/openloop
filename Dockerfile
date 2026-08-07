FROM python:3.12-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY .loop-defaults ./.loop-defaults
COPY config.yaml.example ./

RUN pip install --no-cache-dir -e .

WORKDIR /workspace
ENTRYPOINT ["loop"]
CMD ["--help"]
