#!/bin/bash
# Copy our layer (brick/) to the Brick and install it.
# Usage: ./deploy.sh [user@host]
# The services are not restarted while the Muse screen is open, a call is
# running or a task is being worked on; RESTART=1 ./deploy.sh restarts them
# anyway. FORCE=1 only deploys over what Muse changed: it never forces a restart.
set -euo pipefail
HOST="${1:-${BRICK_HOST:?give the Brick as user@host, or set BRICK_HOST (e.g. root@192.168.1.50)}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OPTS=(-o BatchMode=yes -o ConnectTimeout=8 -o ConnectionAttempts=4)
# Muse may have changed the Brick's software itself (brick.self_update). A
# deploy replaces that, so pull and review it first.
if [ "${FORCE:-0}" != 1 ] && ssh "${OPTS[@]}" "$HOST" '[ -s /mnt/UDISK/brick-muse/state/muse_changed ] || { [ -d /mnt/UDISK/brick-muse/src ] && ! diff -rq /mnt/UDISK/brick-muse/src /mnt/UDISK/brick-muse/base >/dev/null 2>&1; }'; then
    echo "Muse has changed the software on the Brick since your last deploy." >&2
    echo "Run ./pull.sh to bring its version into brick/ and review it (git diff), then deploy." >&2
    echo "FORCE=1 ./deploy.sh deploys over it anyway (Muse's working copy is lost)." >&2
    exit 1
fi
# tar over ssh: the Brick's sftp server can't take `scp -r` into a new directory.
COPYFILE_DISABLE=1 tar -C "$HERE/brick" --exclude __pycache__ -cf - . |
    ssh "${OPTS[@]}" "$HOST" 'rm -rf /tmp/brick-muse-stage && mkdir -p /tmp/brick-muse-stage && tar -C /tmp/brick-muse-stage -xf -'
ssh "${OPTS[@]}" "$HOST" "FORCE=${RESTART:-0} OWNER_DEPLOY=1 sh /tmp/brick-muse-stage/install.sh && rm -rf /tmp/brick-muse-stage"
