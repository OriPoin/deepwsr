#!/usr/bin/env bash
set -euo pipefail

# Clean profile locks from previous runs (container recreate leaves stale locks)
rm -f /config/cdp-profile/SingletonLock /config/cdp-profile/SingletonSocket /config/cdp-profile/SingletonCookie 2>/dev/null || true

# Start watchdog in background (monitors CDP health, kills PID 1 on persistent failure)
echo "Starting chrome-watchdog" >&2
/usr/local/bin/chrome-watchdog.sh &

exec /init "$@"