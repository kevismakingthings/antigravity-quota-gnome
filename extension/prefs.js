/**
 * Antigravity Quota — GTK4 + Libadwaita Preferences UI (GNOME 48/49/50)
 */

import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

function addComboSetting(group, settings, key, title, subtitle, options) {
    const labels = options.map(o => o.label);
    const values = options.map(o => o.value);

    const row = new Adw.ComboRow({
        title,
        subtitle,
        model: Gtk.StringList.new(labels),
    });

    const currentVal = settings.get_string(key);
    const idx = Math.max(0, values.indexOf(currentVal));
    row.selected = idx;

    row.connect('notify::selected', () => {
        const chosen = values[row.selected];
        if (chosen && chosen !== settings.get_string(key))
            settings.set_string(key, chosen);
    });

    group.add(row);
    return row;
}

function addSwitchSetting(group, settings, key, title, subtitle) {
    const row = new Adw.SwitchRow({title, subtitle});
    settings.bind(key, row, 'active', Gio.SettingsBindFlags.DEFAULT);
    group.add(row);
    return row;
}

function addSpinSetting(group, settings, key, title, subtitle, lower, upper, step) {
    const row = new Adw.SpinRow({
        title,
        subtitle,
        adjustment: new Gtk.Adjustment({
            lower,
            upper,
            step_increment: step,
            page_increment: step * 5,
            value: settings.get_int(key),
        }),
    });
    settings.bind(key, row, 'value', Gio.SettingsBindFlags.DEFAULT);
    group.add(row);
    return row;
}

export default class AntigravityQuotaPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        window.set_default_size(560, 660);

        // ── Page 1: Display & Surfaces ──────────────────────────────────────
        const displayPage = new Adw.PreferencesPage({
            title: 'Display',
            icon_name: 'preferences-desktop-display-symbolic',
        });

        const modesGroup = new Adw.PreferencesGroup({
            title: 'Display Modes',
            description: 'Enable the GNOME top-bar popover, the pinned wallpaper widget, or both.',
        });
        addSwitchSetting(
            modesGroup, settings, 'show-topbar',
            'GNOME Top-Bar Pill & Popover',
            'Compact quota pill in the top bar with a Material 3 popover sheet'
        );
        addComboSetting(
            modesGroup, settings, 'topbar-position',
            'Top-Bar Alignment',
            'Position inside the GNOME top bar',
            [
                {value: 'right', label: 'Right (System Tray)'},
                {value: 'center', label: 'Center (Next to Clock)'},
                {value: 'left', label: 'Left (Next to Activities)'},
            ]
        );
        addSwitchSetting(
            modesGroup, settings, 'show-desktop-widget',
            'Pinned Desktop Widget',
            'Pins the Material 3 card directly onto your Ubuntu Wayland desktop layer'
        );
        displayPage.add(modesGroup);

        const desktopGroup = new Adw.PreferencesGroup({
            title: 'Pinned Desktop Widget Layout',
            description: 'Automatically respects the top bar and Ubuntu Dock work area.',
        });
        addComboSetting(
            desktopGroup, settings, 'desktop-corner',
            'Anchor Corner',
            'Primary monitor corner for the desktop widget',
            [
                {value: 'top-right', label: 'Top Right'},
                {value: 'bottom-right', label: 'Bottom Right'},
                {value: 'top-left', label: 'Top Left'},
                {value: 'bottom-left', label: 'Bottom Left'},
            ]
        );
        addSpinSetting(desktopGroup, settings, 'desktop-margin-x', 'Horizontal Margin (px)', 'Distance from left/right work-area edge', 0, 400, 4);
        addSpinSetting(desktopGroup, settings, 'desktop-margin-y', 'Vertical Margin (px)', 'Distance from top/bottom work-area edge', 0, 400, 4);
        addSpinSetting(desktopGroup, settings, 'desktop-opacity', 'Widget Opacity (%)', 'Overall translucency on the desktop wallpaper', 50, 100, 2);
        displayPage.add(desktopGroup);

        const appearanceGroup = new Adw.PreferencesGroup({
            title: 'Material 3 Appearance',
        });
        addComboSetting(
            appearanceGroup, settings, 'theme-mode',
            'Surface Theme',
            'Follow Ubuntu Light/Dark style automatically or override',
            [
                {value: 'auto', label: 'Follow Ubuntu System Theme'},
                {value: 'dark', label: 'Material 3 Dark Surface'},
                {value: 'light', label: 'Material 3 Light Surface'},
            ]
        );
        addSwitchSetting(
            appearanceGroup, settings, 'expand-models-default',
            'Expand Model Groups by Default',
            'Show Gemini 4 and Partner model quota bars immediately'
        );
        displayPage.add(appearanceGroup);

        window.add(displayPage);

        // ── Page 2: Alerts & Preview ────────────────────────────────────────
        const alertsPage = new Adw.PreferencesPage({
            title: 'Alerts & Preview',
            icon_name: 'preferences-system-notifications-symbolic',
        });

        const jobsGroup = new Adw.PreferencesGroup({
            title: 'Active Jobs (All Environments)',
            description: 'Live tracking across Antigravity App, CLI, IDE, Remote CLI, and ACP IDE extensions.',
        });
        addSwitchSetting(
            jobsGroup, settings, 'show-running-jobs',
            'Show Running Jobs & Current Step',
            'Display active jobs, environment badges, and live step progress inside the widget and popover'
        );
        addSwitchSetting(
            jobsGroup, settings, 'show-jobs-in-topbar',
            'Show Active Job Count in Top Bar',
            'Append running or waiting-for-approval job counts to the GNOME top-bar pill'
        );
        addSwitchSetting(
            jobsGroup, settings, 'notify-job-complete',
            'Notify on Job Completion / Input Needed',
            'Send a native Ubuntu notification when a running job finishes or pauses for approval'
        );
        alertsPage.add(jobsGroup);

        const notifyGroup = new Adw.PreferencesGroup({
            title: 'Quota Alerts',
            description: 'Native Ubuntu notifications when limits get low or reset back to 100%.',
        });
        addSwitchSetting(
            notifyGroup, settings, 'enable-notifications',
            'Desktop Notifications',
            'Notify once per reset window when crossing the warning threshold'
        );
        addSpinSetting(
            notifyGroup, settings, 'warn-threshold',
            'Low-Quota Warning Threshold (%)',
            'Highlights gauges in amber and triggers alerts at or below this percentage',
            5, 50, 5
        );
        alertsPage.add(notifyGroup);

        const demoGroup = new Adw.PreferencesGroup({
            title: 'Demo / Preview Mode',
            description: 'Preview every Antigravity plan layout on your desktop without touching live quota.',
        });
        addSwitchSetting(
            demoGroup, settings, 'demo-mode',
            'Enable Demo Mode',
            'Overrides live `agy` snapshots with realistic simulated countdowns'
        );
        addComboSetting(
            demoGroup, settings, 'demo-scenario',
            'Simulated Plan State',
            'Choose which Antigravity plan tier to preview',
            [
                {value: 'pro', label: 'Google AI Pro (Healthy)'},
                {value: 'low', label: 'Google AI Pro (Low / Overage Armed)'},
                {value: 'ultra', label: 'Google AI Ultra 20×'},
                {value: 'team', label: 'Google Workspace Team Premium'},
            ]
        );
        alertsPage.add(demoGroup);

        window.add(alertsPage);
    }
}
