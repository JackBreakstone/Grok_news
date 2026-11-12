#!/bin/sh
cd /workspace || exit 1
if curl -sf -o /dev/null --max-time 2 http://127.0.0.1:8080/; then
  PYTHONPATH=/workspace/news_agent/src PYTHONUNBUFFERED=1 python3 -m news_agent.resume || true
  exit 0
fi
npm run dev > /tmp/pult-dev.log 2>&1 &
i=0
while [ "$i" -lt 40 ]; do
  if curl -sf -o /dev/null --max-time 1 http://127.0.0.1:8080/; then
    PYTHONPATH=/workspace/news_agent/src PYTHONUNBUFFERED=1 python3 -m news_agent.resume || true
    exit 0
  fi
  i=$((i + 1))
  sleep 0.5
done
exit 1
