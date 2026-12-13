# Base image with Python 3.11 slim
FROM python:3.11-slim

# Install timezone data and fonts for matplotlib/mplfinance chart rendering
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    fonts-dejavu-core \
    fonts-freefont-ttf \
    && rm -rf /var/lib/apt/lists/*

# Copy uv binary for fast, low-memory package installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install Python dependencies first for Docker layer caching
COPY src/requirements.txt ./src/requirements.txt
RUN uv pip install --system --no-cache -r src/requirements.txt

# Copy application source, shared model registry submodule, and helper tools
COPY src/ ./src/
COPY ai_models/ ./ai_models/
COPY tools/ ./tools/

# Run as non-root user with writable app and matplotlib cache directories
RUN useradd --create-home --shell /bin/bash botuser \
    && mkdir -p /tmp/matplotlib /app/output \
    && chown -R botuser:botuser /app /tmp/matplotlib

USER botuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/matplotlib \
    DISABLE_AUTO_UPDATE=true \
    TZ=Asia/Jerusalem

CMD ["python", "src/main.py"]
