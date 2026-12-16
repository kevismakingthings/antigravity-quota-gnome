#!/usr/bin/env bash
set -euo pipefail

UUID="antigravity-quota@kevismakingthings.github.io"
EXT_DST="${HOME}/.local/share/gnome-shell/extensions/${UUID}"
BIN_DST="${HOME}/.local/bin"
SHARE_DST="${HOME}/.local/share/antigravity-quota-gnome"
SYSTEMD_DST="${HOME}/.config/systemd/user"

echo "==> Uninstalling Antigravity Quota GNOME Extension"

if command -v gnome-extensions >/dev/null 2>&1; then
  gnome-extensions disable "${UUID}" 2>/dev/null || true
fi

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now antigravity-quota-sync.timer 2>/dev/null || true
  rm -f "${SYSTEMD_DST}/antigravity-quota-sync.timer" "${SYSTEMD_DST}/antigravity-quota-sync.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi

rm -rf "${EXT_DST}" "${SHARE_DST}"
rm -f "${BIN_DST}/antigravity-quota-sync" "${BIN_DST}/antigravity-statusline-bridge"

if [ -n "${XDG_RUNTIME_DIR:-}" ]; then
  rm -rf "${XDG_RUNTIME_DIR}/antigravity-quota"
fi

echo "  ✓ Uninstalled cleanly."
echo "  (If you enabled --with-statusline, remove the statusLine block from ~/.gemini/antigravity-cli/settings.json.)"
