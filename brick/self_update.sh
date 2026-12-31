#!/bin/sh
# Put Muse's edits to the Brick's own software into service, safely.
#   self_update.sh update "<what changed and why>"
#   self_update.sh restore-factory ["<why>"]
#
# Three copies of this software (the brick/ directory of the owner's
# repository) live under /mnt/UDISK/brick-muse:
#   src/      Muse's working copy: the only place Muse edits
#   base/     the version that is installed and running now
#   factory/  the version the owner last deployed from their Mac
#
# update:
#   1. check src: Python and shell syntax, command definitions, guide size,
#      nothing that looks like a secret, a self-test for every command
#   2. if the edits touch a protected file (protected_paths.txt): keep them as
#      a proposal for the owner, put src back to base, install nothing
#   3. install src, restart the services
#   4. wait for brickd to answer and musegadget to register with Muse again,
#      then run every command's self-test. On success src becomes the new
#      base (the old one is kept in backups/).
#   5. otherwise install base again. If that does not come up either, install
#      factory.
# restore-factory: install the owner's version and make it src and base.
#
# What runs is the INSTALLED copy (bin/self_update.sh), not the one in src that
# is being judged. The outcome goes to state/self_update.json and is appended
# to state/self_update.history.jsonl; the full output to log/self_update.log.
BM=/mnt/UDISK/brick-muse
# install.sh replaces this file while it runs, so run from a copy.
if [ -z "$SELF_UPDATE_COPY" ]; then
    cp "$0" /tmp/brick-muse-selfupdate.sh && SELF_UPDATE_COPY=1 exec /bin/sh /tmp/brick-muse-selfupdate.sh "$@"
fi
. "$BM/env.sh"
PY="$BM/python/bin/python3"
SRC="$BM/src"; BASE="$BM/base"; FACTORY="$BM/factory"
STATE="$BM/state"; LOG="$BM/log/musegadget.log"
MODE="${1:-}"; MESSAGE="${2:-}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$STATE" "$BM/log" "$BM/backups" "$BM/proposals" "$BM/changes"
exec 9>"$STATE/self_update.lock"
flock -n 9 || { echo "another self-update is running" >&2; exit 1; }
exec >"$BM/log/self_update.log" 2>&1
echo "== $MODE at $STAMP: $MESSAGE"

finish() {   # finish <result> <detail>
    "$PY" - "$1" "$2" "$MODE" "$MESSAGE" "$STAMP" "${CHANGED:-}" <<'PY' >"$STATE/self_update.json.new"
import json, sys, time
result, detail, mode, message, stamp, changed = sys.argv[1:7]
print(json.dumps({"result": result, "detail": detail, "mode": mode, "message": message, "id": stamp,
                  "changed": [c for c in changed.split("\n") if c],
                  "finished": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False))
PY
    mv "$STATE/self_update.json.new" "$STATE/self_update.json"
    cat "$STATE/self_update.json" >>"$STATE/self_update.history.jsonl"
    echo "== $1: $2"
    [ "$1" = failed ] && exit 1
    exit 0
}

copy_tree() {   # copy_tree <from> <to>: replace <to> with a copy of <from>
    rm -rf "$2.new" && mkdir -p "$2.new" && cp -a "$1/." "$2.new/" && rm -rf "$2" && mv "$2.new" "$2"
}

install_from() {    # install_from <tree>: install it and restart the services
    MARK=$(wc -c <"$LOG" 2>/dev/null || echo 0)
    # 9>&-: the services install.sh starts must not inherit (and so hold) the lock.
    FORCE=1 sh "$1/install.sh" 9>&-
}

healthy() {     # brickd answers, and musegadget registered with Muse since the restart
    n=0
    while [ "$n" -lt 75 ]; do
        if curl -s -m 3 http://127.0.0.1:8377/status >/dev/null 2>&1 \
                && tail -c +"$((MARK + 1))" "$LOG" 2>/dev/null | grep -q "registered with the Muse"; then
            return 0
        fi
        n=$((n + 1)); sleep 1
    done
    echo "the services did not come up within 75 s (brickd answering and musegadget registered with Muse):"
    tail -c +"$((MARK + 1))" "$LOG" 2>/dev/null | tail -15
    return 1
}

selftest() {
    "$PY" "$BM/selftest.py" || { echo "the self-test failed (see above)"; return 1; }
}

in_call() { curl -s -m 3 http://127.0.0.1:8377/status 2>/dev/null | grep -q '"voice_call": "[^i]'; }

restore_factory() {     # restore_factory <why>
    echo "== restore factory: $1"
    [ -f "$FACTORY/install.sh" ] || return 1
    # Keep what Muse had, for the owner to look at.
    if ! diff -rq "$SRC" "$FACTORY" >/dev/null 2>&1; then
        copy_tree "$SRC" "$BM/proposals/$STAMP-before-factory-restore"
        echo "$1" >"$BM/proposals/$STAMP-before-factory-restore.txt"
    fi
    install_from "$FACTORY" || return 1
    copy_tree "$FACTORY" "$BASE" && copy_tree "$FACTORY" "$SRC"
    rm -f "$STATE/muse_changed"
    healthy
}

case "$MODE" in
restore-factory)
    in_call && finish failed "a voice call is running; hang up first"
    if restore_factory "${MESSAGE:-asked for}"; then
        finish restored "the owner's original version is installed and working again. What was in src before is kept in $BM/proposals/$STAMP-before-factory-restore (if it differed)."
    fi
    finish failed "the owner's original version was installed but the services did not come up; the owner has to look at the Brick. See the log."
    ;;
update) ;;
*) echo "usage: self_update.sh update \"<message>\" | restore-factory [\"<why>\"]" >&2; exit 2 ;;
esac

[ -n "$MESSAGE" ] || finish failed "a message saying what changed and why is required"
[ -d "$SRC" ] && [ -d "$BASE" ] || finish failed "no working copy at $SRC; the owner has to deploy first"
in_call && finish failed "a voice call is running; installing would cut it off. Try again after the call."

echo "== checks"
cd "$SRC" || finish failed "no working copy at $SRC"
"$PY" - <<'PY' || finish failed "the files in src did not pass the checks; see log_tail. Nothing was installed."
import ast, glob, json, os, re, subprocess, sys
from musegadget import commands
bad = []
for path in glob.glob("*.py"):
    try:
        ast.parse(open(path, encoding="utf-8").read(), path)
    except SyntaxError as exc:
        bad.append(f"{path}: {exc}")
for path in glob.glob("*.sh") + ["musegadget", "app/launch.sh"]:
    if not os.path.exists(path):
        continue
    done = subprocess.run(["sh", "-n", path], capture_output=True, text=True)
    if done.returncode:
        bad.append(f"{path}: {done.stderr.strip()}")
specs = glob.glob("commands.d/*.json")
for path in specs:
    name = os.path.basename(path)[:-len(".json")]
    try:
        command = commands.parse(name, json.load(open(path, encoding="utf-8")))
    except (ValueError, commands.InvalidCommand) as exc:
        bad.append(f"{path}: {exc}")
        continue
    if not name.startswith("brick."):
        bad.append(f"{path}: command files are named brick.<name>.json")
    if command.argv[0] != "/mnt/UDISK/brick-muse/python/bin/python3":
        bad.append(f"{path}: exec must start with /mnt/UDISK/brick-muse/python/bin/python3")
for needed in ("brick.status", "brick.self_update", "brick.self_update_status", "brick.restore_original"):
    if f"commands.d/{needed}.json" not in specs:
        bad.append(f"commands.d/{needed}.json is gone: Muse could not check or repair the Brick")
for needed in ("install.sh", "self_update.sh", "selftest.py", "protected_paths.txt", "guard.sh", "stayon.sh", "tune.sh", "service.sh",
               "boot.sh", "env.sh", "musegadget", "brickd.py", "office.py", "i18n.py", "brick_cmd.py", "muse_service.py", "muse_call.py", "tv_player.py", "tv_resolver.py",
               "ble_server.py", "sitecustomize.py", "guide.md", "SELF_UPDATE.md", "app/launch.sh", "app/config.json",
               "web/index.html", "web/brick.js", "web/room.js", "web/screens.js",
               "web/media.js", "web/game2048.js", "web/style.css"):
    if not os.path.exists(needed):
        bad.append(f"{needed} is missing")
if os.path.exists("guide.md"):
    size = os.path.getsize("guide.md")
    if not 0 < size <= 4096:
        bad.append(f"guide.md is {size} bytes; musegadget accepts 1 to 4096")
secret = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bmgst_[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}"
                    r"|\bsk-[A-Za-z0-9_-]{30,}|\bAKIA[0-9A-Z]{16}\b"
                    r"|(?i:(password|passwd|token|secret|api[_-]?key)\s*[=:]\s*[\"'][^\"'\s]{12,}[\"'])")
for root, dirs, files in os.walk("."):
    dirs[:] = [d for d in dirs if d != "__pycache__"]
    for name in files:
        path = os.path.join(root, name)[2:]
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        if path != "self_update.sh" and secret.search(text):
            bad.append(f"{path}: looks like it contains a secret; secrets never go in this software")
print("\n".join(bad) or "all checks passed")
sys.exit(1 if bad else 0)
PY
"$PY" "$BM/selftest.py" --check "$SRC" \
    || finish failed "every command needs a self-test file in selftests/; nothing was installed. See log_tail."

echo "== what changed"
CHANGED=$("$PY" - "$SRC" "$BASE" <<'PY'
import filecmp, os, sys
src, base = sys.argv[1:3]
def files(top):
    out = set()
    for root, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        out.update(os.path.relpath(os.path.join(root, n), top) for n in names if not n.endswith(".pyc"))
    return out
a, b = files(src), files(base)
print("\n".join(sorted(p for p in a | b if p not in a or p not in b
                       or not filecmp.cmp(os.path.join(src, p), os.path.join(base, p), shallow=False))))
PY
)
if [ -z "$CHANGED" ]; then
    finish ok "src is the same as what is installed; nothing to do"
fi
echo "$CHANGED"

echo "== protected files"
TOUCHED=$(echo "$CHANGED" | "$PY" -c '
import fnmatch, sys
globs = [l.strip() for l in open(sys.argv[1]) if l.strip() and not l.startswith("#")]
print("\n".join(p for p in sys.stdin.read().split("\n") if p and any(fnmatch.fnmatch(p, g) for g in globs)))
' "$BM/protected_paths.txt") || finish failed "could not read $BM/protected_paths.txt; nothing was installed"
if [ -n "$TOUCHED" ]; then
    echo "these protected files were changed:"; echo "$TOUCHED"
    copy_tree "$SRC" "$BM/proposals/$STAMP" && echo "$MESSAGE" >"$BM/proposals/$STAMP.txt" \
        && diff -ruN "$BASE" "$SRC" >"$BM/proposals/$STAMP.diff"
    copy_tree "$BASE" "$SRC"
    finish proposed "Not installed: this change touches protected files ($(echo $TOUCHED)), which only the owner can approve. It is kept in $BM/proposals/$STAMP (with $STAMP.diff) and src is back to the installed version. Tell the owner; they review it from their Mac with ./pull.sh and deploy it themselves."
fi
echo "none"
diff -ruN "$BASE" "$SRC" >"$BM/changes/$STAMP.diff"

echo "== install"
if install_from "$SRC" && healthy && selftest; then
    copy_tree "$BASE" "$BM/backups/$STAMP"
    copy_tree "$SRC" "$BASE"
    # Keep the ten newest backups.
    ls -d "$BM"/backups/*/ 2>/dev/null | sort | head -n -10 | while read -r old; do rm -rf "$old"; done
    echo "$STAMP" >>"$STATE/muse_changed"
    finish ok "installed and working. The change is recorded in $BM/changes/$STAMP.diff; the previous version is in $BM/backups/$STAMP."
fi

echo "== restore the previous version"
if install_from "$BASE" && healthy; then
    finish failed "the new version did not come up or did not pass the self-test, so the previous one was put back and is working. Your edits are still in $SRC; fix them and try again, or copy $BASE over it to give up. See log_tail for why."
fi
if restore_factory "the update $STAMP failed and the previous version did not come back"; then
    finish failed "the new version failed and the previous one did not come back either, so the owner's original version was installed and is working. Your edits are kept in $BM/proposals/$STAMP-before-factory-restore."
fi
finish failed "the new version failed and neither the previous nor the owner's original version came up; the owner has to look at the Brick"
