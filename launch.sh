#!/bin/bash
cd "$(dirname "$0")"
uvicorn server:app &
sleep 2

if command -v xdg-open &>/dev/null; then
  xdg-open http://localhost:8000      # Linux
elif command -v open &>/dev/null; then
  open http://localhost:8000          # macOS
fi

wait
