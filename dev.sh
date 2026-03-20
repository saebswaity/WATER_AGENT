#!/bin/bash
# Dev mode — with auto-reload. Use Ctrl+C to stop cleanly.
# If ghosts appear, run: ./start.sh (it cleans up first)

PORT=8000

# Kill anything on the port first
PIDS=$(netstat -ano 2>/dev/null | grep ":$PORT.*LISTEN" | awk '{print $NF}' | sort -u)
if [ -n "$PIDS" ]; then
    echo "Cleaning up old processes..."
    for PID in $PIDS; do
        taskkill //F //PID "$PID" 2>/dev/null || kill -9 "$PID" 2>/dev/null
    done
    sleep 2
fi

# Trap Ctrl+C to kill all python children
trap 'echo "Stopping..."; taskkill //F //IM python.exe 2>/dev/null; exit 0' INT TERM

echo "Starting dev server on port $PORT (Ctrl+C to stop)..."
cd "$(dirname "$0")"
python -m uvicorn kernel.server:app --host 127.0.0.1 --port $PORT --reload
