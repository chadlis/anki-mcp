#!/usr/bin/env bash
# Install (or refresh) the anki-mcp extras add-on into Anki's add-on folder.
#
# Run it on the machine where Anki runs (Mac P), then restart Anki.
# Idempotent: re-running it just refreshes the copy. The add-on is separate
# from AnkiConnect, so an AnkiConnect update does not remove it; re-run this
# script only after pulling a new version of this repo.
#
# Usage: scripts/install_ankiconnect_extras.sh [--check]
#   --check  only test whether the extra actions answer on AnkiConnect
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$REPO_DIR/ankiconnect_extras"
URL="${ANKI_CONNECT_URL:-http://localhost:8765}"

case "$(uname -s)" in
  Darwin) BASE="$HOME/Library/Application Support/Anki2/addons21" ;;
  Linux)  BASE="${XDG_DATA_HOME:-$HOME/.local/share}/Anki2/addons21" ;;
  *)      BASE="$APPDATA/Anki2/addons21" ;;
esac
DEST="$BASE/anki_mcp_extras"

check() {
  local out
  out=$(curl -s --max-time 5 "$URL" -d '{"action":"modelUseCounts","version":6}' || true)
  if [[ "$out" == *'"error": null'* || "$out" == *'"error":null'* ]]; then
    echo "OK: AnkiConnect answers modelUseCounts at $URL"
  else
    echo "Not active yet at $URL (Anki closed, not restarted, or AnkiConnect missing): ${out:-no answer}"
    return 1
  fi
}

if [[ "${1:-}" == "--check" ]]; then check; exit $?; fi

[[ -d "$BASE" ]] || { echo "Anki add-on folder not found: $BASE" >&2; exit 1; }
mkdir -p "$DEST"
cp "$SRC/__init__.py" "$SRC/manifest.json" "$DEST/"
echo "Installed to $DEST"
echo "Restart Anki, then run: $0 --check"
