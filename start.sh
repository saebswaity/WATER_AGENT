#!/bin/bash
# Start Water Container — kills any existing server first

PORT=8000

# Find and kill any process on our port
echo "Checking port $PORT..."
PIDS=$(netstat -ano 2>/dev/null | grep ":$PORT.*LISTEN" | awk '{print $NF}' | sort -u)
if [ -n "$PIDS" ]; then
    echo "Killing existing processes: $PIDS"
    for PID in $PIDS; do
        taskkill //F //PID "$PID" 2>/dev/null || kill -9 "$PID" 2>/dev/null
    done
    sleep 2
fi

# Start fresh — NO --reload (avoids orphan child processes on Windows)
echo "Starting Water Container on port $PORT..."
cd "$(dirname "$0")"
python -m uvicorn kernel.server:app --host 127.0.0.1 --port $PORT
