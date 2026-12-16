#!/usr/bin/env bash
set -euo pipefail

UUID="antigravity-quota@kevismakingthings.github.io"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXT_DST="${HOME}/.local/share/gnome-shell/extensions/${UUID}"
BIN_DST="${HOME}/.local/bin"
SHARE_DST="${HOME}/.local/share/antigravity-quota-gnome"
SYSTEMD_DST="${HOME}/.config/systemd/user"

WITH_STATUSLINE=false
ENABLE_DEMO=false

for arg in "$@"; do
  case "$arg" in
    --with-statusline) WITH_STATUSLINE=true ;;
    --demo) ENABLE_DEMO=true ;;
    -h|--help)
      cat <<'EOF'
Install Antigravity Quota for Ubuntu 26.04 LTS (GNOME 50 / Wayland).

Usage: ./install.sh [options]

Options:
  --with-statusline   Also configure `statusLine` in ~/.gemini/antigravity-cli/settings.json
                      for instant zero-polling live updates during `agy` CLI sessions.
  --demo              Start with Demo Mode enabled so you can preview the widget immediately.
  -h, --help          Show this help message.
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "==> Installing Antigravity Quota GNOME 50 Extension"

# 1. Compile GSettings schema
if ! command -v glib-compile-schemas >/dev/null 2>&1; then
  echo "Error: glib-compile-schemas not found. Install libglib2.0-bin:" >&2
  echo "  sudo apt install libglib2.0-bin" >&2
  exit 1
fi
glib-compile-schemas "${REPO_DIR}/extension/schemas"

# 2. Install GNOME Shell extension files
mkdir -p "${EXT_DST}"
rm -rf "${EXT_DST:?}"/*
cp -r "${REPO_DIR}/extension/"* "${EXT_DST}/"
echo "  ✓ Extension installed to ${EXT_DST}"

# 3. Install Python sync daemon & statusLine bridge
mkdir -p "${BIN_DST}" "${SHARE_DST}"
cp "${REPO_DIR}/daemon/antigravity-quota-sync.py" "${SHARE_DST}/antigravity-quota-sync.py"
cp "${REPO_DIR}/daemon/antigravity-statusline-bridge.py" "${SHARE_DST}/antigravity-statusline-bridge.py"
chmod +x "${SHARE_DST}/antigravity-quota-sync.py" "${SHARE_DST}/antigravity-statusline-bridge.py"
ln -sf "${SHARE_DST}/antigravity-quota-sync.py" "${BIN_DST}/antigravity-quota-sync"
ln -sf "${SHARE_DST}/antigravity-statusline-bridge.py" "${BIN_DST}/antigravity-statusline-bridge"
echo "  ✓ Sync daemon installed to ${BIN_DST}/antigravity-quota-sync"

# 4. Install & enable systemd --user timer
mkdir -p "${SYSTEMD_DST}"
cp "${REPO_DIR}/systemd/antigravity-quota-sync.service" "${SYSTEMD_DST}/"
cp "${REPO_DIR}/systemd/antigravity-quota-sync.timer" "${SYSTEMD_DST}/"
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload || true
  systemctl --user enable --now antigravity-quota-sync.timer || true
  echo "  ✓ Enabled systemd user timer (5-min background refresh)"
fi

# 5. Optional: wire Antigravity CLI statusLine hook
if [ "${WITH_STATUSLINE}" = true ]; then
  python3 - <<'PY'
import json, shutil
from pathlib import Path

cfg_path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
cfg_path.parent.mkdir(parents=True, exist_ok=True)
data = {}
if cfg_path.is_file():
    shutil.copy2(cfg_path, cfg_path.with_suffix(".json.bak"))
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        data = {}

data["statusLine"] = {
    "command": "~/.local/bin/antigravity-statusline-bridge",
    "type": "command",
    "enabled": True,
    "stack_with_default": True,
}
cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
print(f"  ✓ Configured statusLine hook in {cfg_path} (backup at settings.json.bak)")
PY
fi

# 6. Run initial sync
"${BIN_DST}/antigravity-quota-sync" || true

# 7. Enable extension (if running inside a live GNOME session)
if [ "${ENABLE_DEMO}" = true ] && command -v gsettings >/dev/null 2>&1; then
  gsettings --schemadir "${EXT_DST}/schemas" set org.gnome.shell.extensions.antigravity-quota demo-mode true || true
fi

if command -v gnome-extensions >/dev/null 2>&1; then
  if gnome-extensions enable "${UUID}" 2>/dev/null; then
    echo "  ✓ Enabled GNOME extension ${UUID}"
  else
    echo ""
    echo "NOTE (Wayland / GNOME 50): Because this is a freshly installed extension,"
    echo "log out and log back in once so GNOME Shell discovers it, then run:"
    echo "  gnome-extensions enable ${UUID}"
  fi
fi

echo ""
echo "Done! Customize modes, desktop corner, theme, or Demo Mode anytime with:"
echo "  gnome-extensions prefs ${UUID}"
