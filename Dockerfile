FROM python:3.12-slim

# Install git + Node.js (cell can build React, Vite, etc.)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    nodejs \
    npm \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd -m -s /bin/bash cell

WORKDIR /app

# Install dependencies
COPY pyproject.toml .
RUN pip install --no-cache-dir .

# Copy kernel (read-only in production via docker-compose)
COPY kernel/ kernel/
COPY cell.yaml .
COPY CLAUDE.md .

# Create workspace directories (will be mounted as volume)
RUN mkdir -p workspace/pages workspace/tools workspace/ui workspace/uploads workspace/sidecar workspace/data db \
    && chown -R cell:cell workspace db

# Switch to non-root user
USER cell

# Init workspace git
RUN cd workspace && git init && git config user.email "cell@water.container" && git config user.name "water-cell" \
    && git commit --allow-empty -m "Cell born"

EXPOSE 8000 8001

CMD ["uvicorn", "kernel.server:app", "--host", "0.0.0.0", "--port", "8000"]
