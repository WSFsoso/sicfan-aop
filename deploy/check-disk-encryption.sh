#!/usr/bin/env bash
# Report whether the AOP data volumes sit on encrypted block devices.
#
# This is a read-only preflight, it does not modify anything. It prints the
# mount source and whether the backing block device is a dm-crypt/LUKS mapping
# for the paths that hold AOP data. Cloud-provider volume encryption does not
# always appear in lsblk; treat "unknown" as "verify with the provider console".
set -euo pipefail

PATHS=(
  "${AOP_DB_PATH:-/var/lib/aop}"
  "${AOP_DSH_HOME_ROOT:-/var/lib/aop/dsh-home}"
  "${AOP_WORKSPACE_ROOT:-/var/lib/aop/workspaces}"
  "${AOP_BACKUP_DIR:-/var/backups/aop}"
)

status=0
for path in "${PATHS[@]}"; do
  if [[ ! -e "$path" ]]; then
    echo "$path: MISSING"
    continue
  fi
  source="$(findmnt -no SOURCE -T "$path" 2>/dev/null || true)"
  target="$(findmnt -no TARGET -T "$path" 2>/dev/null || true)"
  fstype="$(findmnt -no FSTYPE -T "$path" 2>/dev/null || true)"
  if [[ "$source" == /dev/mapper/* || "$source" == /dev/dm-* ]]; then
    encrypted="yes(dm)"
  else
    parent="$(lsblk -no PKNAME "$source" 2>/dev/null | head -1 || true)"
    if [[ -n "$parent" ]] && lsblk -no TYPE "/dev/$parent" 2>/dev/null | grep -q '^crypt$'; then
      encrypted="yes(parent)"
    else
      encrypted="unknown"
      status=1
    fi
  fi
  echo "$path -> mount=$target source=$source fstype=$fstype encrypted=$encrypted"
done

echo
echo "LUKS/dm-crypt devices:"
lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINTS 2>/dev/null | grep -E 'crypt|LUKS' || echo "(none detected)"
exit "$status"
