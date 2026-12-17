# Antigravity Quota & Live Jobs — Ubuntu GNOME 50 Extension

A polished, modern **Google Material 3 Expressive** desktop widget and GNOME top-bar popover for **Ubuntu 26.04 LTS (GNOME 50 · Wayland)** that shows:

1. **Current Antigravity plan usage, model limits, AI Credit overages, and reset dates**
2. **Live running jobs from every Antigravity environment** (**App**, **CLI**, **IDE**, **Remote CLI**, and **ACP IDE extensions** like VS Code / JetBrains / Android Studio / Zed) along with each job's **current step**, checklist progress bar, subagent count, and waiting-for-approval alerts

— all while consuming **0% of your Antigravity model quota** and **~5–12 MB RAM**.

## Highlights

- **Built natively for Ubuntu 26.04 LTS / GNOME 50 Wayland:**
  - **GNOME Top-Bar Pill + Material 3 Popover** (`✦ 76% · 2 running` / `✦ 76% · 3h 14m`) with color-coded status indicator (turns amber when a job needs your approval or quota is low).
  - **Pinned Desktop Widget** placed directly on the GNOME wallpaper layer (`_backgroundGroup`), automatically respecting the top bar and Ubuntu Dock work area — never appears in Alt-Tab or Overview.
  - Toggle either mode (or run both together) in native GTK4 + Libadwaita Preferences.
- **Cross-Environment Active Jobs + Live Step Tracking:**
  - Automatically wires a zero-overhead global lifecycle hook (`~/.gemini/config/hooks.json`) shared by **Antigravity App**, **CLI (`agy`)**, **Antigravity IDE**, and **ACP IDE extensions**.
  - Enriches active **CLI** and **`agy --remote-agent`** cloud sessions via the optional `statusLine` bridge (`--with-statusline`).
  - Passively scans recently active `~/.gemini/*/brain/**/transcript.jsonl` logs as a fallback.
  - Shows each running job's **environment badge** (`App`, `CLI`, `IDE`, `Remote`, `IDE Ext`), workspace/task title, **current live step** (from `update_steps`, `update_focus`, or active tool action), mini step progress bar (`Step 3/6`), elapsed time, and active subagent count.
- **Material 3 Expressive Form:**
  - Frosted dark & light tonal surfaces that sync automatically with Ubuntu's Light/Dark style toggle.
  - Crisp Cairo-drawn rounded pill progress meters that scale cleanly on Wayland fractional displays.
- **Plan-Aware UI:**
  - **Personal Plans (Free / AI Plus / Google AI Pro / Google AI Ultra 5× & 20×):** 5-hour & weekly windows, Gemini 4 family vs. Partner model groups, and a live **AI Credit Overages** toggle (`useG1Credits`).
  - **Google Workspace (Team Standard / Team Premium / Workspace PAYG):** Automatically switches to **Gemini Teams Quota** and **Workspace AI Credits**.
  - **BYOK (`GEMINI_API_KEY`):** Clearly shows API Key mode when local requests bypass plan quota.
- **Built-in Demo / Preview Mode:** Preview all quota tiers and simulated concurrent jobs right on your desktop.

## Quick Install (Ubuntu 26.04.1 LTS)

```bash
git clone https://github.com/kevismakingthings/antigravity-quota-gnome.git
cd antigravity-quota-gnome

# Recommended: installs extension, 5-min quota timer, global cross-environment
# job hook (~/.gemini/config/hooks.json), and CLI statusLine bridge:
./install.sh --with-statusline

# Or preview immediately with simulated plans & active jobs:
./install.sh --demo
```

> **Wayland Reload Note:** On GNOME 50 (Wayland), newly added or updated extension ES modules are loaded on session start. Log out and log back in once after installing or updating, then ensure it's enabled:
> ```bash
> gnome-extensions enable antigravity-quota@kevismakingthings.github.io
> ```

Open Preferences anytime:
```bash
gnome-extensions prefs antigravity-quota@kevismakingthings.github.io
```

## Architecture

```text
┌────────────────────────────────────────────────────────────────────┐
│ Data Layer (0% LLM quota · Python 3 stdlib only)                   │
│  • All Surfaces: ~/.gemini/config/hooks.json → antigravity-job-    │
│                  hook → atomic jobs/<rootId>.json (live steps!)    │
│  • Active CLI:   agy statusLine → antigravity-statusline-bridge    │
│                  → state.json + jobs/cli-*.json (incl. Remote CLI) │
│  • Idle / Sync:  systemd --user timer (5m) → antigravity-quota-    │
│                  sync (`agy usage --json` + transcript scan)       │
└───────────────────────────────┬────────────────────────────────────┘
                                │ Gio.FileMonitor (~0% idle CPU)
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│ GNOME Shell 50 Extension (Wayland-native GJS · ~5–12 MB RAM)       │
│  • Top-Bar Pill + Material 3 Popover (PanelMenu.Button)            │
│  • Pinned Wallpaper Desktop Widget (_backgroundGroup)              │
│  • GTK4 + Libadwaita Preferences (prefs.js + GSettings)            │
│  • Native Ubuntu notifications (low quota, reset, job done/input)  │
└────────────────────────────────────────────────────────────────────┘
```

> **Note on cloud-only Web Remote Agents:** Agents launched purely inside the browser at `antigravity.google.com` run in remote Google cloud VMs and do not execute local Linux hooks. Local App, CLI, IDE, IDE extensions, and CLI-attached `agy --remote-agent` sessions are tracked automatically in real time.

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
