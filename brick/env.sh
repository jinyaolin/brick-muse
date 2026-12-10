# Environment for every musegadget process on the Brick. Sourced, not run.
BM=/mnt/UDISK/brick-muse
export PATH="$BM/python/bin:$PATH"
export PYTHONUNBUFFERED=1
# Tina Linux ships no CA certificates; use the certifi bundle.
export SSL_CERT_FILE="$BM/python/lib/python3.12/site-packages/certifi/cacert.pem"
# /var is tmpfs here, so state lives on internal storage.
export MUSEGADGET_STATE_DIR="$BM/state"
export MUSEGADGET_COMMANDS_DIR="$BM/commands.d"
export MUSEGADGET_SOCKET=/tmp/musegadget/musegadget.sock
# The Brick has only the root account.
export MUSEGADGET_RUN_AS=root
