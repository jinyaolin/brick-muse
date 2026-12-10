#!/bin/sh
# Save this Brick's Muse SDK token (from gadgets.muse.ai > Account > SDK tokens).
# Asks for it without echoing, so it never lands in shell history or a chat.
BM=/mnt/UDISK/brick-muse
printf 'Paste the SDK token (it will not be shown), then press Enter: '
stty -echo 2>/dev/null
read -r token
stty echo 2>/dev/null
echo
case "$token" in
    mgst_*) ;;
    *) echo "That does not look like an SDK token (it should start with mgst_)." >&2; exit 1 ;;
esac
mkdir -p "$BM/state"
chmod 700 "$BM/state"
umask 077
printf '%s\n' "$token" > "$BM/state/sdk_token"
"$BM/bin/musegadget" info | grep -i 'token'
