#!/bin/sh
set -eu

: "${DSH_HOME:?DSH_HOME is required}"
: "${DSH_PUBLIC_URL:?DSH_PUBLIC_URL is required, for example https://alice.example.com/}"
: "${DSH_PUBLIC_HOST:?DSH_PUBLIC_HOST is required, for example alice.example.com}"

host_ip="$(hostname -i | awk '{print $1}')"
exec dsh web \
  --no-open \
  --host "$host_ip" \
  --port "${DSH_WEB_PORT:-3080}" \
  --public-url "$DSH_PUBLIC_URL" \
  --trusted-host "$DSH_PUBLIC_HOST"
