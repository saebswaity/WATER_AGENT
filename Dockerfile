FROM python:3.12-slim

# Install git + Node.js + Playwright system deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    nodejs \
    npm \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd -m -s /bin/bash cell

WORKDIR /app

# Install Python dependencies
COPY pyproject.toml .
RUN pip install --no-cache-dir .

# Install Playwright + Chromium (for browse tool)
RUN pip install --no-cache-dir playwright \
    && playwright install chromium --with-deps

# Copy kernel
COPY kernel/ kernel/
COPY cell.yaml .
COPY CLAUDE.md .

# Create workspace directories
RUN mkdir -p workspace/pages workspace/tools workspace/ui workspace/uploads workspace/data db \
    && chown -R cell:cell workspace db

# Switch to non-root user
USER cell

# Init workspace git
RUN cd workspace && git init && git config user.email "cell@water.container" && git config user.name "water-cell" \
    && git commit --allow-empty -m "Cell born"

EXPOSE 8000

CMD ["uvicorn", "kernel.server:app", "--host", "0.0.0.0", "--port", "8000"]
