#!/bin/bash
# Bring Muse's version of the Brick's software back to this repository, so you
# can read what it changed (git diff), keep or undo it, and commit.
# Usage: ./pull.sh [user@host]
#   brick/          <- the Brick's installed version (base), replacing what is here
#   muse-changes/   <- the record: history, each change's diff, proposals waiting for you
# Commit or stash your own edits to brick/ first: they are overwritten.
set -euo pipefail
HOST="${1:-${BRICK_HOST:?give the Brick as user@host, or set BRICK_HOST (e.g. root@192.168.1.50)}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OPTS=(-o BatchMode=yes -o ConnectTimeout=8 -o ConnectionAttempts=4)
BM=/mnt/UDISK/brick-muse
if [ -n "$(git -C "$HERE" status --porcelain -- brick 2>/dev/null)" ] && [ "${FORCE:-0}" != 1 ]; then
    echo "brick/ has uncommitted changes; commit or stash them first (FORCE=1 to overwrite)." >&2
    exit 1
fi
ssh "${OPTS[@]}" "$HOST" "[ -d $BM/base ]" || { echo "no $BM/base on the Brick; deploy first" >&2; exit 1; }
rm -rf "$HERE/brick.pulled" && mkdir "$HERE/brick.pulled"
ssh "${OPTS[@]}" "$HOST" "tar -C $BM/base -cf - ." | tar -C "$HERE/brick.pulled" -xf -
rm -rf "$HERE/brick" && mv "$HERE/brick.pulled" "$HERE/brick"
mkdir -p "$HERE/muse-changes"
ssh "${OPTS[@]}" "$HOST" "cd $BM && tar -cf - changes proposals state/self_update.history.jsonl 2>/dev/null" \
    | tar -C "$HERE/muse-changes" -xf - 2>/dev/null || true
ssh "${OPTS[@]}" "$HOST" "rm -f $BM/state/muse_changed"
echo "Pulled. Review with: git -C $HERE status && git -C $HERE diff -- brick"
ssh "${OPTS[@]}" "$HOST" "diff -rq $BM/src $BM/base >/dev/null 2>&1" \
    || echo "Note: Muse's working copy (src) has edits it has not installed yet; a deploy will discard them."
