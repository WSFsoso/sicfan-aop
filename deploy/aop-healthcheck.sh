#!/usr/bin/env bash
# Local health probe with state-change alerting.
#
# Probes the hub /readyz. Logs every state transition to stderr (journald) and,
# when AOP_ALERT_WEBHOOK is set, POSTs a JSON alert {"text": "..."} on
# OK -> FAIL and FAIL -> OK. Repeated failures do not re-alert on every run.
#
# Environment:
#   AOP_HEALTH_URL=http://127.0.0.1:8787/readyz
#   AOP_ALERT_WEBHOOK=            # optional HTTP(S) endpoint receiving {"text": "..."}
#   AOP_HEALTH_STATE_DIR=/run/aop-healthcheck
#   AOP_HEALTH_RETRIES=3
set -u

URL="${AOP_HEALTH_URL:-http://127.0.0.1:8787/readyz}"
WEBHOOK="${AOP_ALERT_WEBHOOK:-}"
STATE_DIR="${AOP_HEALTH_STATE_DIR:-/run/aop-healthcheck}"
RETRIES="${AOP_HEALTH_RETRIES:-3}"
STAMP="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

if ! mkdir -p "$STATE_DIR" 2>/dev/null; then
  STATE_DIR="/tmp/aop-healthcheck"
  mkdir -p "$STATE_DIR" 2>/dev/null || STATE_DIR="/tmp"
fi
STATE_FILE="$STATE_DIR/state"

notify() {
  local text="$1"
  echo "aop-healthcheck[$STAMP]: $text" >&2
  if [[ -n "$WEBHOOK" ]]; then
    local escaped
    escaped="$(printf '%s' "$text" | sed 's/\\/\\\\/g; s/"/\\"/g')"
    if ! curl -fsS -m 8 -X POST -H 'Content-Type: application/json' \
      -d "{\"text\":\"$escaped\"}" "$WEBHOOK" >/dev/null 2>&1; then
      echo "aop-healthcheck[$STAMP]: webhook delivery failed" >&2
    fi
  fi
}

healthy=0
detail=""
for attempt in $(seq 1 "$RETRIES"); do
  if body="$(curl -fsS --max-time 5 "$URL" 2>&1)"; then
    healthy=1
    detail="$body"
    break
  fi
  detail="$body"
  if [[ "$attempt" -lt "$RETRIES" ]]; then
    sleep 2
  fi
done

previous="$(cat "$STATE_FILE" 2>/dev/null || echo unknown)"
if [[ "$healthy" -eq 1 ]]; then
  echo "aop-healthcheck[$STAMP]: OK $URL ${detail:0:120}"
  if [[ "$previous" == "fail" ]]; then
    notify "SicFAN 恢复：$URL 已恢复健康"
  fi
  echo ok > "$STATE_FILE"
  exit 0
fi

echo "aop-healthcheck[$STAMP]: FAIL $URL: ${detail:0:200}" >&2
if [[ "$previous" != "fail" ]]; then
  notify "SicFAN 不可用：$URL 探测失败（${detail:0:120}）"
else
  echo "aop-healthcheck[$STAMP]: still failing (no repeat alert)" >&2
fi
echo fail > "$STATE_FILE"
exit 1
