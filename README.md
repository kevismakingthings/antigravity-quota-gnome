# Antigravity Quota — Ubuntu GNOME 50 Desktop Widget & Top-Bar Indicator

A polished, modern **Google Material 3 Expressive** desktop widget and GNOME top-bar popover for **Ubuntu 26.04 LTS (GNOME 50 · Wayland)** that displays your live **Google Antigravity** plan usage, model quota limits, AI Credit overages, and reset dates — while consuming **0% of your Antigravity model quota** and **~5–12 MB RAM**.

## Highlights

- **Built natively for Ubuntu 26.04 LTS / GNOME 50 Wayland:**
  - **GNOME Top-Bar Pill + Material 3 Popover** (`✦ 76% · 3h 14m`) with color-coded status indicator.
  - **Pinned Desktop Widget** placed directly on the GNOME wallpaper layer (`_backgroundGroup`), automatically respecting the top bar and Ubuntu Dock work area — never appears in Alt-Tab or Overview.
  - Toggle either mode (or run both together) in native GTK4 + Libadwaita Preferences.
- **Material 3 Expressive Form:**
  - Frosted dark & light tonal surfaces that sync automatically with Ubuntu's Light/Dark style toggle.
  - Crisp Cairo-drawn rounded pill progress meters that scale cleanly on Wayland fractional displays.
  - Tabular-numeral countdown timers (`3h 14m`) and local reset dates (`Today, 4:30 AM`, `Mon, Dec 21 · 12:00 AM`).
- **Plan-Aware UI:**
  - **Personal Plans (Free / AI Plus / Google AI Pro / Google AI Ultra 5× & 20×):** 5-hour & weekly windows, Gemini 4 family vs. Partner model groups, and a live **AI Credit Overages** toggle (`useG1Credits`).
  - **Google Workspace (Team Standard / Team Premium / Workspace PAYG):** Automatically switches to **Gemini Teams Quota** and **Workspace AI Credits** (without inapplicable consumer 5h/weekly timers).
  - **BYOK (`GEMINI_API_KEY`):** Clearly shows API Key mode when local requests bypass plan quota.
- **Zero-Quota Live Data Feed:**
  - `systemd --user` timer polls `agy usage --json` every 5 minutes when idle (metadata only — zero LLM tokens).
  - Optional `statusLine.command` bridge pipes live JSON snapshots from active `agy` CLI sessions straight to `$XDG_RUNTIME_DIR/antigravity-quota/state.json` via `Gio.FileMonitor`.
- **Built-in Demo / Preview Mode:** Preview *AI Pro Healthy*, *AI Pro Low/Overage*, *AI Ultra 20×*, and *Workspace Team Premium* right on your desktop before signing into `agy`.

## Quick Install (Ubuntu 26.04.1 LTS)

```bash
git clone https://github.com/kevismakingthings/antigravity-quota-gnome.git
cd antigravity-quota-gnome

# Standard install (GNOME 50 extension + 5-min systemd user timer)
./install.sh

# Or also wire the `agy` CLI statusLine hook for instant live updates during CLI sessions:
./install.sh --with-statusline

# Want to preview immediately with simulated plans?
./install.sh --demo
```

> **Wayland First-Install Note:** On GNOME 50 (Wayland), newly added extensions are discovered on session start. If `gnome-extensions enable` doesn't immediately see the extension, **log out and log back in once**, then run:
> ```bash
> gnome-extensions enable antigravity-quota@kevismakingthings.github.io
> ```

Open Preferences anytime:
```bash
gnome-extensions prefs antigravity-quota@kevismakingthings.github.io
```

## Architecture

```text
┌────────────────────────────────────────────────────────────────┐
│ Data Layer (0% LLM quota · Python 3 stdlib only)               │
│  • Active CLI:  agy statusLine hook → antigravity-statusline-  │
│                 bridge → atomic write to state.json            │
│  • Idle / App:  systemd --user timer (5m) → antigravity-quota- │
│                 sync (`agy usage --json`) → state.json         │
└──────────────────────────────┬─────────────────────────────────┘
                               │ Gio.FileMonitor (~0% idle CPU)
                               ▼
┌────────────────────────────────────────────────────────────────┐
│ GNOME Shell 50 Extension (Wayland-native GJS · ~5–12 MB RAM)   │
│  • Top-Bar Indicator + Material 3 Popover (PanelMenu.Button)   │
│  • Pinned Wallpaper Desktop Widget (_backgroundGroup)          │
│  • GTK4 + Libadwaita Preferences (prefs.js + GSettings)        │
│  • Native Ubuntu low-quota & quota-reset notifications         │
└────────────────────────────────────────────────────────────────┘
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
node --test tests/quotaModel.test.mjs
glib-compile-schemas --strict extension/schemas
```

## Uninstall

```bash
./uninstall.sh
```

## License

MIT
