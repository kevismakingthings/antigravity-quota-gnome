/**
 * Antigravity Quota — GNOME Shell 48/49/50 Extension (Ubuntu 26.04 LTS Wayland)
 *
 * Provides:
 *  1. Native GNOME Top-Bar Pill + Material 3 Expressive Popover
 *  2. True Pinned Desktop Widget anchored cleanly onto the wallpaper layer
 *     (`Main.layoutManager._backgroundGroup`) respecting top bar & Ubuntu Dock
 *  3. Event-driven `Gio.FileMonitor` watching `state.json` from `agy`
 *  4. Automatic Ubuntu Light/Dark theme synchronization & low-quota/reset alerts
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {buildViewModel, getDemoJobs, getDemoState} from './lib/quotaModel.js';
import {QuotaCard} from './lib/cardRenderer.js';

const AntigravityIndicator = GObject.registerClass(
class AntigravityIndicator extends PanelMenu.Button {
    _init(extensionPath, callbacks) {
        super._init(0.0, 'Antigravity Quota', false);

        this._callbacks = callbacks;
        this._sparkIcon = Gio.icon_new_for_string(
            `${extensionPath}/icons/antigravity-spark-symbolic.svg`
        );

        const box = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-topbar-box',
            y_align: Clutter.ActorAlign.CENTER,
        });

        this._dot = new St.Bin({
            style_class: 'agq-topbar-dot agq-dot-primary',
            width: 7,
            height: 7,
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(this._dot);

        this._icon = new St.Icon({
            gicon: this._sparkIcon,
            icon_size: 14,
            style_class: 'system-status-icon agq-topbar-icon',
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(this._icon);

        this._label = new St.Label({
            text: 'Quota',
            style_class: 'agq-topbar-label',
            y_align: Clutter.ActorAlign.CENTER,
        });
        box.add_child(this._label);

        this.add_child(box);

        // Embed Material 3 card inside a non-reactive menu item
        this._cardItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
            style_class: 'agq-popover-item',
        });

        this._card = new QuotaCard({
            extensionPath,
            isDesktop: false,
            ...callbacks,
        });
        this._cardItem.add_child(this._card.actor);
        this.menu.addMenuItem(this._cardItem);

        this.menu.connect('open-state-changed', (_menu, isOpen) => {
            this._callbacks.onPopoverStateChanged?.(isOpen);
        });
    }

    update(vm, uiState) {
        this._label.text = vm.topBarText;
        this._dot.style_class = `agq-topbar-dot agq-dot-${vm.topBarDot}`;
        try {
            this._card.render(vm, uiState);
        } catch (err) {
            console.error('[antigravity-quota] Popover render error:', err);
        }
    }

    destroy() {
        this._card?.destroy();
        this._card = null;
        super.destroy();
    }
});

export default class AntigravityQuotaExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._interfaceSettings = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});

        this._rawState = null;
        this._rawJobs = [];
        this._previousJobStatus = new Map();
        this._isSyncing = false;
        this._popoverOpen = false;
        this._showDetails = this._settings.get_boolean('expand-models-default');
        this._notifiedLowKeys = new Set();
        this._previousBucketPct = new Map();

        this._indicator = null;
        this._desktopContainer = null;
        this._desktopCard = null;
        this._fileMonitors = [];
        this._signalIds = [];
        this._interfaceSignalId = null;
        this._layoutSignalIds = [];
        this._tickTimerId = null;
        this._debounceTimerId = null;
        this._jobsDebounceTimerId = null;

        // Keys that require rebuilding panel/desktop actors vs lightweight re-render
        const surfaceKeys = [
            'show-topbar',
            'topbar-position',
            'show-desktop-widget',
            'desktop-opacity',
        ];
        const positionKeys = [
            'desktop-corner',
            'desktop-margin-x',
            'desktop-margin-y',
        ];
        const refreshKeys = [
            'theme-mode',
            'warn-threshold',
            'demo-mode',
            'demo-scenario',
            'enable-notifications',
            'show-running-jobs',
            'show-jobs-in-topbar',
            'notify-job-complete',
        ];
        for (const key of surfaceKeys) {
            this._signalIds.push(this._settings.connect(`changed::${key}`, () => {
                this._rebuildSurfaces();
                this._refreshUI();
            }));
        }
        for (const key of positionKeys) {
            this._signalIds.push(this._settings.connect(`changed::${key}`, () => {
                this._positionDesktopWidget();
            }));
        }
        for (const key of refreshKeys) {
            this._signalIds.push(this._settings.connect(`changed::${key}`, () => {
                this._refreshUI();
            }));
        }

        // React to Ubuntu Dark/Light style toggle
        this._interfaceSignalId = this._interfaceSettings.connect('changed::color-scheme', () => {
            this._refreshUI();
        });

        // Reposition desktop widget when displays or dock workareas change
        this._layoutSignalIds.push(
            Main.layoutManager.connect('monitors-changed', () => this._positionDesktopWidget())
        );
        this._layoutSignalIds.push(
            global.display.connect('workareas-changed', () => this._positionDesktopWidget())
        );

        this._rebuildSurfaces();
        this._setupFileMonitors();
        this._loadJobsFromDisk(false);
        this._loadStateFromDisk();
        this._startTickTimer();

        // Trigger a fresh background sync if not in demo mode and no recent file exists
        if (!this._settings.get_boolean('demo-mode') && !this._rawState)
            this._triggerSyncAsync();
    }

    disable() {
        if (this._tickTimerId) {
            GLib.Source.remove(this._tickTimerId);
            this._tickTimerId = null;
        }
        if (this._debounceTimerId) {
            GLib.Source.remove(this._debounceTimerId);
            this._debounceTimerId = null;
        }
        if (this._jobsDebounceTimerId) {
            GLib.Source.remove(this._jobsDebounceTimerId);
            this._jobsDebounceTimerId = null;
        }

        for (const mon of this._fileMonitors) {
            try {
                mon.cancel();
            } catch (_e) {
                // ignore
            }
        }
        this._fileMonitors = [];

        if (this._settings) {
            for (const id of this._signalIds)
                this._settings.disconnect(id);
        }
        this._signalIds = [];

        if (this._interfaceSettings && this._interfaceSignalId) {
            this._interfaceSettings.disconnect(this._interfaceSignalId);
            this._interfaceSignalId = null;
        }

        if (this._layoutSignalIds.length === 2) {
            Main.layoutManager.disconnect(this._layoutSignalIds[0]);
            global.display.disconnect(this._layoutSignalIds[1]);
        }
        this._layoutSignalIds = [];

        this._destroyIndicator();
        this._destroyDesktopWidget();

        this._settings = null;
        this._interfaceSettings = null;
        this._rawState = null;
        this._rawJobs = [];
        this._previousJobStatus.clear();
        this._notifiedLowKeys.clear();
        this._previousBucketPct.clear();
    }

    _getCallbacks() {
        return {
            onRefresh: () => this._triggerSyncAsync(),
            onToggleDetails: () => {
                this._showDetails = !this._showDetails;
                this._refreshUI();
                this._positionDesktopWidget();
            },
            onToggleOverage: enabled => this._toggleOverageAsync(enabled),
            onOpenPrefs: () => {
                this._indicator?.menu?.close();
                this.openPreferences();
            },
            onPopoverStateChanged: isOpen => {
                this._popoverOpen = isOpen;
                this._restartTickTimer();
                if (isOpen) {
                    this._refreshUI();
                    this._triggerJobScanAsync();
                }
            },
        };
    }

    _rebuildSurfaces() {
        const showTopbar = this._settings.get_boolean('show-topbar');
        const showDesktop = this._settings.get_boolean('show-desktop-widget');
        const topbarPos = this._settings.get_string('topbar-position') || 'right';

        // Top-Bar Indicator + Popover
        this._destroyIndicator();
        if (showTopbar) {
            this._indicator = new AntigravityIndicator(this.path, this._getCallbacks());
            Main.panel.addToStatusArea(this.uuid, this._indicator, 1, topbarPos);
        }

        // Pinned Desktop Widget on Ubuntu GNOME Wallpaper Layer
        this._destroyDesktopWidget();
        if (showDesktop) {
            this._desktopCard = new QuotaCard({
                extensionPath: this.path,
                isDesktop: true,
                ...this._getCallbacks(),
            });
            this._desktopContainer = new St.Bin({
                child: this._desktopCard.actor,
                reactive: true,
            });

            const opacityPct = Math.max(50, Math.min(100, this._settings.get_int('desktop-opacity')));
            this._desktopContainer.opacity = Math.round((opacityPct / 100) * 255);

            const bgGroup = Main.layoutManager._backgroundGroup || Main.uiGroup;
            bgGroup.add_child(this._desktopContainer);
            this._positionDesktopWidget();
        }
    }

    _destroyIndicator() {
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }

    _destroyDesktopWidget() {
        if (this._desktopCard) {
            this._desktopCard.destroy();
            this._desktopCard = null;
        }
        if (this._desktopContainer) {
            const parent = this._desktopContainer.get_parent();
            if (parent)
                parent.remove_child(this._desktopContainer);
            this._desktopContainer.destroy();
            this._desktopContainer = null;
        }
    }

    _positionDesktopWidget() {
        if (!this._desktopContainer || !this._settings)
            return;

        const monitorIdx = Main.layoutManager.primaryIndex;
        const workArea = Main.layoutManager.getWorkAreaForMonitor(monitorIdx);
        if (!workArea)
            return;

        const [, natW] = this._desktopContainer.get_preferred_width(-1);
        const [, natH] = this._desktopContainer.get_preferred_height(natW || 356);
        const cardW = natW || 356;
        const cardH = natH || 340;

        const corner = this._settings.get_string('desktop-corner') || 'top-right';
        const marginX = this._settings.get_int('desktop-margin-x');
        const marginY = this._settings.get_int('desktop-margin-y');

        let x = workArea.x + workArea.width - cardW - marginX;
        let y = workArea.y + marginY;

        if (corner === 'top-left') {
            x = workArea.x + marginX;
            y = workArea.y + marginY;
        } else if (corner === 'bottom-left') {
            x = workArea.x + marginX;
            y = workArea.y + workArea.height - cardH - marginY;
        } else if (corner === 'bottom-right') {
            x = workArea.x + workArea.width - cardW - marginX;
            y = workArea.y + workArea.height - cardH - marginY;
        }

        x = Math.max(workArea.x, Math.min(x, workArea.x + workArea.width - cardW));
        y = Math.max(workArea.y, Math.min(y, workArea.y + workArea.height - cardH));
        this._desktopContainer.set_position(Math.round(x), Math.round(y));
    }

    _resolveIsDark() {
        const mode = this._settings?.get_string('theme-mode') || 'auto';
        if (mode === 'dark')
            return true;
        if (mode === 'light')
            return false;
        const scheme = this._interfaceSettings?.get_string('color-scheme') || 'default';
        if (scheme === 'prefer-dark')
            return true;
        const gtkTheme = (this._interfaceSettings?.get_string('gtk-theme') || '').toLowerCase();
        return gtkTheme.endsWith('-dark');
    }

    _getStatePaths() {
        const paths = [];
        const runtimeDir = GLib.get_user_runtime_dir();
        if (runtimeDir)
            paths.push(GLib.build_filenamev([runtimeDir, 'antigravity-quota', 'state.json']));
        const cacheDir = GLib.get_user_cache_dir();
        if (cacheDir)
            paths.push(GLib.build_filenamev([cacheDir, 'antigravity-quota', 'state.json']));
        return paths;
    }

    _getJobsDirs() {
        return this._getStatePaths().map(p =>
            GLib.build_filenamev([GLib.path_get_dirname(p), 'jobs'])
        );
    }

    _setupFileMonitors() {
        for (const path of this._getStatePaths()) {
            try {
                const dirPath = GLib.path_get_dirname(path);
                GLib.mkdir_with_parents(dirPath, 0o700);
                const dirFile = Gio.File.new_for_path(dirPath);
                const monitor = dirFile.monitor_directory(Gio.FileMonitorFlags.NONE, null);
                monitor.connect('changed', (_mon, file, _other, eventType) => {
                    if (!file || file.get_basename() !== 'state.json')
                        return;
                    if (
                        eventType === Gio.FileMonitorEvent.CHANGES_DONE_HINT ||
                        eventType === Gio.FileMonitorEvent.CREATED ||
                        eventType === Gio.FileMonitorEvent.MOVED_IN ||
                        eventType === Gio.FileMonitorEvent.CHANGED
                    ) {
                        this._scheduleDiskReload();
                    }
                });
                this._fileMonitors.push(monitor);
            } catch (err) {
                console.warn(`[antigravity-quota] FileMonitor setup skipped for ${path}: ${err}`);
            }
        }

        for (const jobsDir of this._getJobsDirs()) {
            try {
                GLib.mkdir_with_parents(jobsDir, 0o700);
                const dirFile = Gio.File.new_for_path(jobsDir);
                const monitor = dirFile.monitor_directory(Gio.FileMonitorFlags.NONE, null);
                monitor.connect('changed', (_mon, file, _other, eventType) => {
                    if (!file)
                        return;
                    const name = file.get_basename() || '';
                    if (!name.endsWith('.json') || name.startsWith('.'))
                        return;
                    if (
                        eventType === Gio.FileMonitorEvent.CHANGES_DONE_HINT ||
                        eventType === Gio.FileMonitorEvent.CREATED ||
                        eventType === Gio.FileMonitorEvent.MOVED_IN ||
                        eventType === Gio.FileMonitorEvent.CHANGED ||
                        eventType === Gio.FileMonitorEvent.DELETED ||
                        eventType === Gio.FileMonitorEvent.MOVED_OUT
                    ) {
                        this._scheduleJobsReload();
                    }
                });
                this._fileMonitors.push(monitor);
            } catch (err) {
                console.warn(`[antigravity-quota] Jobs FileMonitor skipped for ${jobsDir}: ${err}`);
            }
        }
    }

    _scheduleDiskReload() {
        if (this._debounceTimerId)
            GLib.Source.remove(this._debounceTimerId);

        this._debounceTimerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 180, () => {
            this._debounceTimerId = null;
            this._loadStateFromDisk();
            return GLib.SOURCE_REMOVE;
        });
    }

    _scheduleJobsReload() {
        if (this._jobsDebounceTimerId)
            GLib.Source.remove(this._jobsDebounceTimerId);

        this._jobsDebounceTimerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 120, () => {
            this._jobsDebounceTimerId = null;
            this._loadJobsFromDisk(true);
            return GLib.SOURCE_REMOVE;
        });
    }

    _loadJobsFromDisk(shouldRefresh = true) {
        const byId = new Map();
        const decoder = new TextDecoder('utf-8');

        for (const dirPath of this._getJobsDirs()) {
            const dir = Gio.File.new_for_path(dirPath);
            if (!dir.query_exists(null))
                continue;
            try {
                const enumerator = dir.enumerate_children(
                    'standard::name,standard::type',
                    Gio.FileQueryInfoFlags.NONE,
                    null
                );
                let info;
                while ((info = enumerator.next_file(null)) !== null) {
                    const name = info.get_name();
                    if (!name.endsWith('.json') || name.startsWith('.'))
                        continue;
                    const child = dir.get_child(name);
                    try {
                        const [ok, bytes] = child.load_contents(null);
                        if (!ok)
                            continue;
                        const parsed = JSON.parse(decoder.decode(bytes));
                        if (parsed && typeof parsed === 'object' && parsed.id) {
                            const prev = byId.get(parsed.id);
                            const prevTs = prev?.updated_at ? Date.parse(prev.updated_at) : 0;
                            const curTs = parsed.updated_at ? Date.parse(parsed.updated_at) : 0;
                            if (!prev || curTs >= prevTs)
                                byId.set(parsed.id, parsed);
                        }
                    } catch (_e) {
                        // Ignore partially-written or corrupt individual job files
                    }
                }
                enumerator.close(null);
            } catch (err) {
                console.warn(`[antigravity-quota] Could not enumerate ${dirPath}: ${err}`);
            }
        }

        const jobs = Array.from(byId.values());
        this._rawJobs = jobs;
        this._checkJobNotifications(jobs);
        if (shouldRefresh)
            this._refreshUI();
    }

    _checkJobNotifications(jobs) {
        if (!this._settings?.get_boolean('notify-job-complete'))
            return;
        if (this._settings.get_boolean('demo-mode'))
            return;

        for (const job of jobs) {
            if (!job?.id)
                continue;
            const prevStatus = this._previousJobStatus.get(job.id);
            const curStatus = String(job.status || '').toLowerCase();

            if (prevStatus === 'running' && curStatus === 'completed') {
                Main.notify(
                    `Antigravity (${job.environment_label || 'Job'}) Completed`,
                    job.title || 'Job finished'
                );
            } else if (prevStatus === 'running' && curStatus === 'waiting') {
                Main.notify(
                    `Antigravity (${job.environment_label || 'Job'}) Needs Input`,
                    `${job.title || 'Job'}: ${job.current_step || 'Waiting for approval'}`
                );
            }

            this._previousJobStatus.set(job.id, curStatus);
        }
    }

    _loadStateFromDisk() {
        for (const path of this._getStatePaths()) {
            const file = Gio.File.new_for_path(path);
            if (!file.query_exists(null))
                continue;
            try {
                const [ok, bytes] = file.load_contents(null);
                if (!ok)
                    continue;
                const text = new TextDecoder('utf-8').decode(bytes);
                const parsed = JSON.parse(text);
                if (parsed && typeof parsed === 'object') {
                    this._rawState = parsed;
                    this._checkNotifications(parsed);
                    this._refreshUI();
                    return;
                }
            } catch (err) {
                console.warn(`[antigravity-quota] Could not read ${path}: ${err}`);
            }
        }
        this._refreshUI();
    }

    _getSyncCommandPath() {
        const home = GLib.get_home_dir();
        const candidates = [
            GLib.build_filenamev([home, '.local', 'bin', 'antigravity-quota-sync']),
            GLib.build_filenamev([home, '.local', 'share', 'antigravity-quota-gnome', 'antigravity-quota-sync.py']),
            '/usr/local/bin/antigravity-quota-sync',
        ];
        for (const c of candidates) {
            if (GLib.file_test(c, GLib.FileTest.IS_EXECUTABLE))
                return [c];
            if (GLib.file_test(c, GLib.FileTest.EXISTS))
                return ['python3', c];
        }
        return ['antigravity-quota-sync'];
    }

    _triggerSyncAsync() {
        if (this._settings?.get_boolean('demo-mode')) {
            this._refreshUI();
            return;
        }
        if (this._isSyncing)
            return;

        this._isSyncing = true;
        this._refreshUI();

        try {
            const argv = [...this._getSyncCommandPath(), '--quiet'];
            const proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
            proc.wait_check_async(null, (_p, res) => {
                try {
                    proc.wait_check_finish(res);
                } catch (err) {
                    console.warn(`[antigravity-quota] Sync subprocess failed: ${err}`);
                } finally {
                    this._isSyncing = false;
                    if (this._settings)
                        this._loadStateFromDisk();
                }
            });
        } catch (err) {
            console.warn(`[antigravity-quota] Could not launch sync daemon: ${err}`);
            this._isSyncing = false;
            this._refreshUI();
        }
    }

    _toggleOverageAsync(enabled) {
        if (this._settings?.get_boolean('demo-mode')) {
            this._demoOverageOverride = enabled;
            this._refreshUI();
            return;
        }

        try {
            const argv = [
                ...this._getSyncCommandPath(),
                '--set-overage',
                enabled ? 'on' : 'off',
                '--quiet',
            ];
            const proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
            proc.wait_check_async(null, (_p, res) => {
                try {
                    proc.wait_check_finish(res);
                } catch (err) {
                    console.warn(`[antigravity-quota] Overage toggle failed: ${err}`);
                } finally {
                    if (this._settings)
                        this._loadStateFromDisk();
                }
            });
        } catch (err) {
            console.warn(`[antigravity-quota] Could not toggle overages: ${err}`);
        }
    }

    _checkNotifications(state) {
        if (!this._settings?.get_boolean('enable-notifications'))
            return;
        if (!state || state.source === 'demo' || state.plan?.is_workspace)
            return;

        const threshold = this._settings.get_int('warn-threshold');
        const buckets = Array.isArray(state.buckets) ? state.buckets : [];

        for (const b of buckets) {
            const pct = b.remaining_percent;
            if (typeof pct !== 'number')
                continue;

            const prevPct = this._previousBucketPct.get(b.id);
            const resetKey = `${b.id}:${b.reset_time || 'none'}`;

            // Low-quota alert (once per reset cycle)
            if (pct <= threshold && !this._notifiedLowKeys.has(resetKey)) {
                this._notifiedLowKeys.add(resetKey);
                Main.notify(
                    'Antigravity Quota Low',
                    `${b.label || b.id} is at ${pct}% remaining.`
                );
            }

            // Reset-refreshed alert (jumped from <= threshold back to >= 95%)
            if (typeof prevPct === 'number' && prevPct <= threshold && pct >= 95) {
                Main.notify(
                    'Antigravity Quota Refreshed',
                    `${b.label || b.id} has reset to ${pct}%.`
                );
            }

            this._previousBucketPct.set(b.id, pct);
        }
    }

    _triggerJobScanAsync() {
        if (!this._settings || this._settings.get_boolean('demo-mode'))
            return;
        if (!this._settings.get_boolean('show-running-jobs'))
            return;
        if (this._isScanningJobs)
            return;

        const now = Date.now();
        if (this._lastJobScanMs && (now - this._lastJobScanMs) < 15000)
            return;

        this._isScanningJobs = true;
        this._lastJobScanMs = now;

        try {
            const argv = [...this._getSyncCommandPath(), '--scan-jobs-only', '--quiet'];
            const proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
            proc.wait_check_async(null, (_p, res) => {
                try {
                    proc.wait_check_finish(res);
                } catch (_err) {
                    // Best-effort passive scan; ignore transient errors
                } finally {
                    this._isScanningJobs = false;
                    if (this._settings)
                        this._loadJobsFromDisk(true);
                }
            });
        } catch (_err) {
            this._isScanningJobs = false;
        }
    }

    _startTickTimer() {
        const intervalSec = this._popoverOpen ? 5 : 30;
        this._tickTimerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, intervalSec, () => {
            this._refreshUI();
            this._triggerJobScanAsync();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _restartTickTimer() {
        if (this._tickTimerId) {
            GLib.Source.remove(this._tickTimerId);
            this._tickTimerId = null;
        }
        this._startTickTimer();
    }

    _refreshUI() {
        if (!this._settings)
            return;

        const nowMs = Date.now();
        const demoMode = this._settings.get_boolean('demo-mode');
        let activeState = this._rawState;
        let activeJobs = this._rawJobs;

        if (demoMode) {
            const scenario = this._settings.get_string('demo-scenario') || 'pro';
            activeState = getDemoState(scenario, nowMs);
            activeJobs = getDemoJobs(scenario, nowMs);
            if (typeof this._demoOverageOverride === 'boolean' && activeState.credits)
                activeState.credits.overages_enabled = this._demoOverageOverride;
        }

        const showJobs = this._settings.get_boolean('show-running-jobs');
        const showJobsInTopBar = showJobs && this._settings.get_boolean('show-jobs-in-topbar');

        const vm = buildViewModel(activeState, {
            nowMs,
            warnThreshold: this._settings.get_int('warn-threshold'),
            includeSeconds: this._popoverOpen,
            jobs: showJobs ? activeJobs : [],
            showJobsInTopBar,
        });

        const uiState = {
            isDark: this._resolveIsDark(),
            showDetails: this._showDetails,
            showJobs,
            isSyncing: this._isSyncing,
        };

        this._indicator?.update(vm, uiState);
        if (this._desktopCard) {
            try {
                this._desktopCard.render(vm, uiState);
                this._positionDesktopWidget();
            } catch (err) {
                console.error('[antigravity-quota] Desktop widget render error:', err);
            }
        }
    }
}
