#!/bin/sh
# Repeat the pinned client comparison from the repository root.
set -eu
umask 077
study=${1-compatibility}
if [ "$#" -gt 1 ] || { [ "$study" != compatibility ] && [ "$study" != typed ]; }; then
    echo "Usage: sh examples/reproduce.sh [compatibility|typed]" >&2
    exit 2
fi
mkdir -p captures
run=$(mktemp -d "$PWD/captures/repro.XXXXXX")
printf 'Results directory: %s\n' "$run"
export HOME="$run/home"
export XDG_DATA_HOME="$HOME/.local/share" XDG_CONFIG_HOME="$HOME/.config"
export XDG_STATE_HOME="$HOME/.local/state" XDG_CACHE_HOME="$HOME/.cache"
export CODEX_HOME="$HOME/.codex"
mkdir -p "$CODEX_HOME"
npm install --prefix "$run" --no-save --no-package-lock --no-audit --no-fund \
  @openai/codex@0.179.0 @opencode/cli@2.6.6
export PATH="$run/node_modules/.bin:$PATH"
test "$(command -v codex)" = "$run/node_modules/.bin/codex"
test "$(command -v opencode)" = "$run/node_modules/.bin/opencode"

if [ "$study" = typed ]; then
    npm install --prefix "$run/preview" --no-save --no-package-lock --no-audit --no-fund \
      @openai/codex@0.180.0-alpha.13
    set -- typed --preview-codex "$run/preview/node_modules/.bin/codex"
else
    set -- compare --opencode-mode both --format jsonl
fi
if ! python3 -m mcp_output_probe "$@" --capture-dir "$run/requests" > "$run/results.jsonl"; then
    printf 'Incomplete run. See %s/results.jsonl for client diagnostics.\n' "$run" >&2
    exit 2
fi
if [ "$study" = typed ]; then
    python3 -I examples/verify.py --typed "$run/results.jsonl"
else
    python3 -I examples/verify.py "$run/results.jsonl"
fi
