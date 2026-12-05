FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY agent_relay ./agent_relay
RUN pip install --no-cache-dir .

EXPOSE 8765
CMD ["python", "-m", "agent_relay", "ui"]
