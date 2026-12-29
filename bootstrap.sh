#!/bin/bash
# One-time setup of a Brick: standalone Python, the upstream Muse SDK and its
# dependencies, onto internal storage (/mnt/UDISK/brick-muse). Then deploy.sh.
# Usage: ./bootstrap.sh [user@host]
set -euo pipefail
HOST="${1:-${BRICK_HOST:?give the Brick as user@host, or set BRICK_HOST (e.g. root@192.168.1.50)}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OPTS=(-o BatchMode=yes -o ConnectTimeout=8 -o ConnectionAttempts=4)
PY_TAG=20261201
PY_FILE="cpython-3.12.16+${PY_TAG}-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz"
PY_SHA=75e8448caee1ad84d8ed3b923e7f48046da746b5f944acc9ff0834b5d27d4f67
BM=/mnt/UDISK/brick-muse

mkdir -p "$HERE/build/python-dl" "$HERE/build/wheels"
# The upstream SDK, kept current: a rerun installs what upstream has now.
# (SDK_REF=<commit|tag> pins it; UPSTREAM_PULL=0 keeps the clone as it is.)
if [ -d "$HERE/upstream" ]; then
    if [ "${UPSTREAM_PULL:-1}" = 1 ]; then
        git -C "$HERE/upstream" fetch -q --depth 1 origin "${SDK_REF:-HEAD}"
        git -C "$HERE/upstream" checkout -q --detach FETCH_HEAD
    fi
else
    git clone -q --depth 1 https://github.com/meta/muse-gadget-sdk.git "$HERE/upstream"
    [ -n "${SDK_REF:-}" ] && { git -C "$HERE/upstream" fetch -q --depth 1 origin "$SDK_REF"; git -C "$HERE/upstream" checkout -q --detach FETCH_HEAD; }
fi
echo "upstream SDK: $(git -C "$HERE/upstream" log --format='%h %ad %s' --date=short -1 | cut -c1-80)"

if ! ssh "${OPTS[@]}" "$HOST" "[ -x $BM/python/bin/python3 ]"; then
    cd "$HERE/build/python-dl"
    [ -f "$PY_FILE" ] || curl -fsSL -o "$PY_FILE" \
        "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PY_FILE//+/%2B}"
    echo "$PY_SHA  $PY_FILE" | shasum -a 256 -c -
    ssh "${OPTS[@]}" "$HOST" "mkdir -p $BM"
    scp -q "${OPTS[@]}" "$PY_FILE" "$HOST:$BM/py.tgz"
    ssh "${OPTS[@]}" "$HOST" "cd $BM && tar xzf py.tgz && rm py.tgz"
fi

cd "$HERE/build"
if [ -z "$(ls wheels/segno*.whl 2>/dev/null)" ]; then
    pip3 download -q -d wheels --only-binary=:all: --python-version 3.12 --implementation cp --abi cp312 \
        --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64 \
        cryptography 'websockets>=15' certifi pillow segno yt-dlp
fi
rm -rf sdk-dist && uv build -q --wheel --out-dir sdk-dist "$HERE/upstream/linux"

ssh "${OPTS[@]}" "$HOST" "rm -rf $BM/wheels && mkdir -p $BM/wheels"
scp -q "${OPTS[@]}" wheels/*.whl sdk-dist/*.whl "$HOST:$BM/wheels/"
ssh "${OPTS[@]}" "$HOST" "cd $BM && ./python/bin/python3 -m pip install -q --no-index --find-links wheels --force-reinstall --root-user-action=ignore musegadget certifi pillow segno yt-dlp && rm -rf wheels && ./python/bin/python3 -m pip list 2>/dev/null | grep -iE 'musegadget|cryptography|websockets|certifi|pillow|segno|yt.dlp'"
