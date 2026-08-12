#!/usr/bin/env bash
# Chrome CDP watchdog — monitors health and exits container on persistent failure
# Docker restart policy handles the container restart.
set -euo pipefail

CDP_HEALTH_URL="http://127.0.0.1:19223/json/version"
CHECK_INTERVAL=30
MAX_FAILURES=2
STARTUP_GRACE=60
FAIL_COUNT=0

echo "chrome-watchdog: waiting ${STARTUP_GRACE}s for Chrome to start..." >&2
sleep "${STARTUP_GRACE}"

echo "chrome-watchdog: monitoring CDP at ${CDP_HEALTH_URL} every ${CHECK_INTERVAL}s, max ${MAX_FAILURES} failures" >&2

while true; do
    if curl -sf --max-time 5 "${CDP_HEALTH_URL}" > /dev/null 2>&1; then
        if [ "${FAIL_COUNT}" -gt 0 ]; then
            echo "chrome-watchdog: CDP recovered after ${FAIL_COUNT} failure(s)" >&2
        fi
        FAIL_COUNT=0
    else
        FAIL_COUNT=$((FAIL_COUNT + 1))
        echo "chrome-watchdog: CDP health check failed (${FAIL_COUNT}/${MAX_FAILURES})" >&2
        if [ "${FAIL_COUNT}" -ge "${MAX_FAILURES}" ]; then
            echo "chrome-watchdog: ${MAX_FAILURES} consecutive failures, killing container..." >&2
            kill -TERM 1
            sleep 5
            kill -KILL 1 2>/dev/null || true
            exit 1
        fi
    fi
    sleep "${CHECK_INTERVAL}"
done