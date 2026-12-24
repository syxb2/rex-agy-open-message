#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_NAME="rex-agy-open-message"
MODULE_NAME="agy_open_message"
REX_SRC_DIR="$SCRIPT_DIR/rex"

SKIP_AGY=0
SKIP_RELOAD=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --skip-agy     Skip installing/updating the agy plugin
  --skip-reload  Skip running `rex config check` and `rex config reload`
  -h, --help     Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --skip-agy)
      SKIP_AGY=1
      ;;
    --skip-reload)
      SKIP_RELOAD=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
  shift
done

if [ -n "${REX_CONFIG:-}" ]; then
  INIT_LUA="$REX_CONFIG"
  REX_CONFIG_DIR="$(dirname "$INIT_LUA")"
else
  REX_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/rex"
  INIT_LUA="$REX_CONFIG_DIR/init.lua"
fi

# 1. Install or update the agy plugin
if [ "$SKIP_AGY" -eq 0 ]; then
  if command -v agy >/dev/null 2>&1; then
    echo "==> Installing agy plugin: $PLUGIN_NAME"
    if ! agy plugin install "$SCRIPT_DIR"; then
      echo "==> Reinstalling existing agy plugin: $PLUGIN_NAME"
      agy plugin uninstall "$PLUGIN_NAME" >/dev/null 2>&1 || true
      agy plugin install "$SCRIPT_DIR"
    fi
  else
    echo "Warning: 'agy' CLI not found in PATH; skipping agy plugin installation." >&2
  fi
fi

# 2. Overwrite all Rex module Lua scripts (everything under rex/ except init.lua)
mkdir -p "$REX_CONFIG_DIR"
installed_modules=0
for src in "$REX_SRC_DIR"/*.lua; do
  [ -e "$src" ] || continue
  base="$(basename "$src")"
  if [ "$base" = "init.lua" ]; then
    continue
  fi
  cp -f "$src" "$REX_CONFIG_DIR/$base"
  echo "==> Installed Rex module (overwritten): $REX_CONFIG_DIR/$base"
  installed_modules=$((installed_modules + 1))
done

if [ "$installed_modules" -eq 0 ]; then
  echo "Error: No Rex module Lua files found in $REX_SRC_DIR" >&2
  exit 1
fi

# 3. Update init.lua only if this plugin is not already configured in it
if [ ! -f "$INIT_LUA" ]; then
  cp "$REX_SRC_DIR/init.lua" "$INIT_LUA"
  echo "==> Created $INIT_LUA with $PLUGIN_NAME configuration"
elif grep -Eq "^[[:space:]]*require[[:space:]]*\(?[[:space:]]*['\"]${MODULE_NAME}['\"]" "$INIT_LUA"; then
  echo "==> Kept $INIT_LUA unchanged ($MODULE_NAME already configured)"
elif grep -Eq "name[[:space:]]*=[[:space:]]*['\"]${MODULE_NAME}['\"]" "$INIT_LUA"; then
  echo "Warning: $INIT_LUA already contains inline '${MODULE_NAME}' action definition; left unchanged." >&2
  echo "         To switch to the modular layout, replace the inline definition with: require(\"${MODULE_NAME}\")" >&2
else
  if [ -s "$INIT_LUA" ]; then
    # Ensure trailing newline before adding a blank separator line
    if [ -n "$(tail -c 1 "$INIT_LUA")" ]; then
      printf '\n' >> "$INIT_LUA"
    fi
    printf '\n' >> "$INIT_LUA"
  fi
  cat "$REX_SRC_DIR/init.lua" >> "$INIT_LUA"
  echo "==> Appended $PLUGIN_NAME configuration to $INIT_LUA"
fi

# 4. Validate and reload Rex configuration
if [ "$SKIP_RELOAD" -eq 0 ]; then
  if command -v rex >/dev/null 2>&1; then
    echo "==> Checking Rex configuration"
    rex config check
    echo "==> Reloading Rex configuration"
    rex config reload
  else
    echo "Warning: 'rex' CLI not found in PATH; please run 'rex config check && rex config reload' manually." >&2
  fi
fi

echo "==> Done."
