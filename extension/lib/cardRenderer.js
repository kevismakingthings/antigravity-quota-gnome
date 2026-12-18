/**
 * Reusable Material 3 Expressive card builder for GNOME Shell 48/49/50.
 *
 * Shared by both the Top-Bar Popover and the Pinned Desktop Widget so both
 * surfaces stay visually identical and respond to Light/Dark theme switches.
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import Pango from 'gi://Pango';
import St from 'gi://St';

const COLORS = {
    dark: {
        primary: [0.541, 0.706, 0.973, 1.0],  // #8AB4F8 (Google Blue 200)
        partner: [0.773, 0.541, 0.976, 1.0],  // #C58AF9 (Google Purple 200)
        good: [0.506, 0.788, 0.584, 1.0],     // #81C995 (Google Green 200)
        teal: [0.302, 0.816, 0.882, 1.0],     // #4DD0E1 (Material Cyan 300)
        warn: [0.992, 0.839, 0.388, 1.0],     // #FDD663 (Google Yellow 200)
        danger: [0.949, 0.545, 0.510, 1.0],   // #F28B82 (Google Red 200)
        track: [0.216, 0.235, 0.286, 1.0],    // #373C49
    },
    light: {
        primary: [0.102, 0.451, 0.910, 1.0],  // #1A73E8 (Google Blue 600)
        partner: [0.482, 0.259, 0.965, 1.0],  // #7B42F6 (Google Violet)
        good: [0.094, 0.502, 0.220, 1.0],     // #188038 (Google Green 600)
        teal: [0.000, 0.475, 0.420, 1.0],     // #00796B (Material Teal 700)
        warn: [0.690, 0.376, 0.000, 1.0],     // #B06000 (Google Amber 800)
        danger: [0.773, 0.133, 0.122, 1.0],   // #C5221F (Google Red 600)
        track: [0.867, 0.890, 0.918, 1.0],    // #DDE3EA
    },
};

function drawRoundedRect(cr, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    if (w <= 0 || h <= 0)
        return;
    cr.newSubPath();
    cr.arc(x + w - radius, y + radius, radius, -Math.PI / 2, 0);
    cr.arc(x + w - radius, y + h - radius, radius, 0, Math.PI / 2);
    cr.arc(x + radius, y + h - radius, radius, Math.PI / 2, Math.PI);
    cr.arc(x + radius, y + radius, radius, Math.PI, (3 * Math.PI) / 2);
    cr.closePath();
}

/**
 * Create a crisp Cairo-drawn Material 3 rounded pill progress bar that scales
 * cleanly at any Wayland fractional display scale.
 */
function createPillGauge({fraction, tone, isDark, height = 8}) {
    const clamped = Math.max(0, Math.min(1, Number.isFinite(fraction) ? fraction : 0));
    const palette = isDark ? COLORS.dark : COLORS.light;
    const fill = palette[tone] || palette.primary;
    const track = palette.track;

    const area = new St.DrawingArea({
        x_expand: true,
        height,
        style_class: 'agq-gauge',
    });

    area.connect('repaint', widget => {
        const cr = widget.get_context();
        const [width, h] = widget.get_surface_size();
        if (width <= 0 || h <= 0) {
            cr.$dispose();
            return;
        }
        const radius = h / 2;

        // Track
        drawRoundedRect(cr, 0, 0, width, h, radius);
        cr.setSourceRGBA(track[0], track[1], track[2], track[3]);
        cr.fill();

        // Fill
        const fillW = clamped > 0 ? Math.max(h, Math.round(width * clamped)) : 0;
        if (fillW > 0) {
            drawRoundedRect(cr, 0, 0, Math.min(width, fillW), h, radius);
            cr.setSourceRGBA(fill[0], fill[1], fill[2], fill[3]);
            cr.fill();
        }

        cr.$dispose();
    });

    return area;
}

function makeLabel(text, styleClass, options = {}) {
    const {wrap = false, ellipsize = true, ...actorProps} = options;
    const label = new St.Label({
        text: text ?? '',
        style_class: styleClass,
        ...actorProps,
    });
    if (wrap) {
        label.clutter_text.line_wrap = true;
        label.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
        label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    } else if (ellipsize) {
        label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
    } else {
        label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    }
    return label;
}

export class QuotaCard {
    /**
     * @param {object} params
     * @param {string} params.extensionPath
     * @param {boolean} params.isDesktop
     * @param {function} params.onRefresh
     * @param {function} params.onToggleDetails
     * @param {function} params.onToggleOverage
     * @param {function} params.onOpenPrefs
     */
    constructor(params) {
        this._extensionPath = params.extensionPath;
        this._isDesktop = Boolean(params.isDesktop);
        this._onRefresh = params.onRefresh;
        this._onToggleDetails = params.onToggleDetails;
        this._onToggleOverage = params.onToggleOverage;
        this._onOpenPrefs = params.onOpenPrefs;

        this._sparkIcon = Gio.icon_new_for_string(
            `${this._extensionPath}/icons/antigravity-spark-symbolic.svg`
        );

        this.actor = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: this._isDesktop
                ? 'agq-card agq-card-desktop agq-dark'
                : 'agq-card agq-card-popover agq-dark',
            reactive: true,
        });
    }

    /**
     * Render the card cleanly from the normalized view-model.
     * @param {object} vm
     * @param {object} uiState
     */
    render(vm, uiState) {
        const isDark = Boolean(uiState.isDark);
        const showDetails = Boolean(uiState.showDetails);
        const showJobs = uiState.showJobs !== false;
        const isSyncing = Boolean(uiState.isSyncing);

        this.actor.style_class = [
            'agq-card',
            this._isDesktop ? 'agq-card-desktop' : 'agq-card-popover',
            isDark ? 'agq-dark' : 'agq-light',
        ].join(' ');

        this.actor.destroy_all_children();

        // 1. Top Identity Bar
        this.actor.add_child(this._buildHeader(vm, showDetails, isSyncing));

        // 2. Optional Alert Banner
        if (vm.alert)
            this.actor.add_child(this._buildAlertBanner(vm.alert));

        // 3. Hero Quota Summary Tonal Card
        this.actor.add_child(this._buildHeroCard(vm, isDark));

        // 4. Live Running Jobs (across App, CLI, IDE, Remote, IDE Extensions)
        if (showJobs && vm.activeJobs && vm.activeJobs.length > 0)
            this.actor.add_child(this._buildActiveJobs(vm.activeJobs, isDark));

        // 5. Collapsible Model Quota Groups
        if (showDetails && vm.modelGroups && vm.modelGroups.length > 0 && !vm.isByok)
            this.actor.add_child(this._buildModelGroups(vm.modelGroups, isDark));

        // 6. AI Credit Overages Row
        if (vm.credits && vm.credits.visible)
            this.actor.add_child(this._buildCreditsRow(vm.credits));

        // 7. Footer Telemetry Row
        this.actor.add_child(this._buildFooter(vm, isSyncing));
    }

    _buildHeader(vm, showDetails, isSyncing) {
        const row = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-header',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });

        const iconBadge = new St.Bin({
            style_class: 'agq-spark-badge',
            y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({
                gicon: this._sparkIcon,
                icon_size: 18,
                style_class: 'agq-spark-icon',
            }),
        });
        row.add_child(iconBadge);

        const idCol = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'agq-identity-col',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });

        const titleRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-title-row',
            y_align: Clutter.ActorAlign.CENTER,
        });
        titleRow.add_child(makeLabel('Antigravity', 'agq-app-title', {ellipsize: false}));
        titleRow.add_child(makeLabel(vm.planName, 'agq-plan-pill', {ellipsize: true}));
        idCol.add_child(titleRow);

        if (vm.email)
            idCol.add_child(makeLabel(vm.email, 'agq-account-email'));

        row.add_child(idCol);

        const actions = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-header-actions',
            y_align: Clutter.ActorAlign.CENTER,
        });

        const refreshBtn = new St.Button({
            style_class: isSyncing ? 'agq-icon-btn agq-icon-btn-busy' : 'agq-icon-btn',
            reactive: true,
            can_focus: true,
            accessible_name: 'Refresh Antigravity quota',
            child: new St.Icon({
                icon_name: 'view-refresh-symbolic',
                icon_size: 14,
            }),
        });
        refreshBtn.connect('clicked', () => this._onRefresh?.());
        actions.add_child(refreshBtn);

        if (!vm.isByok) {
            const toggleBtn = new St.Button({
                style_class: 'agq-icon-btn',
                reactive: true,
                can_focus: true,
                accessible_name: showDetails ? 'Collapse model groups' : 'Expand model groups',
                child: new St.Icon({
                    icon_name: showDetails ? 'pan-down-symbolic' : 'pan-end-symbolic',
                    icon_size: 14,
                }),
            });
            toggleBtn.connect('clicked', () => this._onToggleDetails?.());
            actions.add_child(toggleBtn);
        }

        row.add_child(actions);
        return row;
    }

    _buildAlertBanner(alert) {
        const toneCls = alert.tone === 'danger'
            ? 'agq-alert-danger'
            : (alert.tone === 'warn' ? 'agq-alert-warn' : 'agq-alert-info');

        const box = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: `agq-alert ${toneCls}`,
            x_expand: true,
        });
        box.add_child(new St.Icon({
            icon_name: alert.tone === 'danger'
                ? 'dialog-error-symbolic'
                : (alert.tone === 'warn' ? 'dialog-warning-symbolic' : 'dialog-information-symbolic'),
            icon_size: 15,
            style_class: 'agq-alert-icon',
            y_align: Clutter.ActorAlign.START,
        }));
        box.add_child(makeLabel(alert.text, 'agq-alert-text', {wrap: true, x_expand: true}));
        return box;
    }

    _buildHeroCard(vm, isDark) {
        const card = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'agq-tonal-hero',
            x_expand: true,
        });

        // BYOK mode
        if (vm.isByok) {
            const top = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                x_expand: true,
                y_align: Clutter.ActorAlign.CENTER,
            });
            top.add_child(makeLabel('Gemini API Key Active', 'agq-hero-title', {x_expand: true}));
            top.add_child(makeLabel('BYOK', 'agq-chip agq-chip-good', {ellipsize: false}));
            card.add_child(top);
            card.add_child(makeLabel(
                'Local requests use your personal Gemini API key and do not draw from your Antigravity plan quota. Check usage in Google AI Studio.',
                'agq-body-muted',
                {wrap: true}
            ));
            return card;
        }

        // Google Workspace Team / PAYG mode
        if (vm.isWorkspace) {
            const top = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                x_expand: true,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const left = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                x_expand: true,
            });
            left.add_child(makeLabel('Workspace Entitlement', 'agq-label-muted'));
            left.add_child(makeLabel(
                vm.isPayg ? 'Workspace AI Credits' : 'Gemini Teams Quota',
                'agq-hero-title'
            ));
            top.add_child(left);
            top.add_child(makeLabel(
                vm.isPayg ? 'PAYG' : 'Active Seat',
                'agq-chip agq-chip-good',
                {ellipsize: false}
            ));
            card.add_child(top);

            card.add_child(makeLabel(vm.workspaceNote, 'agq-body-muted', {wrap: true}));

            const sep = new St.Bin({style_class: 'agq-hairline', x_expand: true, height: 1});
            card.add_child(sep);
            card.add_child(makeLabel(vm.workspaceCycle, 'agq-meta-subtle', {wrap: true}));
            return card;
        }

        // Personal Consumer Plan (5-hour + Weekly)
        const primary = vm.shortWindow || vm.weeklyWindow;
        if (!primary) {
            card.add_child(makeLabel('Waiting for quota data…', 'agq-hero-title'));
            card.add_child(makeLabel(
                'Run `agy usage` once or enable Demo Mode in Preferences to preview.',
                'agq-body-muted',
                {wrap: true}
            ));
            return card;
        }

        const primaryLabel = vm.shortWindow ? '5-hour window' : 'Weekly baseline quota';
        const pct = primary.pct ?? 0;
        const tone = primary.severity === 'danger'
            ? 'danger'
            : (primary.severity === 'warn' ? 'warn' : 'primary');

        const headerRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            x_expand: true,
            y_align: Clutter.ActorAlign.END,
        });
        headerRow.add_child(makeLabel(primaryLabel, 'agq-label-muted', {x_expand: true}));

        const pctBox = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-pct-box',
            y_align: Clutter.ActorAlign.END,
        });
        pctBox.add_child(makeLabel(`${pct}%`, `agq-hero-pct agq-tone-${tone}`, {ellipsize: false}));
        pctBox.add_child(makeLabel('left', 'agq-hero-pct-unit', {ellipsize: false}));
        headerRow.add_child(pctBox);
        card.add_child(headerRow);

        card.add_child(createPillGauge({
            fraction: pct / 100,
            tone,
            isDark,
            height: 10,
        }));

        const metaRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-meta-row',
            x_expand: true,
        });
        metaRow.add_child(makeLabel(`Resets in ${primary.countdown}`, 'agq-meta-strong', {x_expand: true}));
        if (primary.resetDateText)
            metaRow.add_child(makeLabel(primary.resetDateText, 'agq-meta-subtle', {ellipsize: false}));
        card.add_child(metaRow);

        // Secondary Weekly Rate Limit row (when both 5-hour & weekly exist)
        if (vm.shortWindow && vm.weeklyWindow) {
            card.add_child(new St.Bin({style_class: 'agq-hairline', x_expand: true, height: 1}));

            const wk = vm.weeklyWindow;
            const wkPct = wk.pct ?? 0;
            const wkTone = wk.severity === 'danger'
                ? 'danger'
                : (wk.severity === 'warn' ? 'warn' : 'good');

            const wkHeader = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                x_expand: true,
            });
            wkHeader.add_child(makeLabel('Weekly rate limit', 'agq-label-muted', {x_expand: true}));
            wkHeader.add_child(makeLabel(`${wkPct}% left`, 'agq-mono-strong', {ellipsize: false}));
            card.add_child(wkHeader);

            card.add_child(createPillGauge({
                fraction: wkPct / 100,
                tone: wkTone,
                isDark,
                height: 6,
            }));

            const wkMeta = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                style_class: 'agq-meta-row',
                x_expand: true,
            });
            wkMeta.add_child(makeLabel(`Resets in ${wk.countdown}`, 'agq-meta-subtle', {x_expand: true}));
            if (wk.resetDateText)
                wkMeta.add_child(makeLabel(wk.resetDateText, 'agq-meta-subtle', {ellipsize: false}));
            card.add_child(wkMeta);
        }

        return card;
    }

    _buildActiveJobs(jobs, isDark) {
        const container = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'agq-jobs-section',
            x_expand: true,
        });

        const headingRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-section-heading-row',
            x_expand: true,
        });
        headingRow.add_child(makeLabel('Active Jobs', 'agq-section-heading', {x_expand: true}));
        headingRow.add_child(makeLabel(
            `${jobs.length} running`,
            'agq-section-heading',
            {ellipsize: false}
        ));
        container.add_child(headingRow);

        const envGaugeTone = {
            app: 'primary',
            cli: 'good',
            ide: 'partner',
            acp: 'partner',
            remote: 'teal',
        };

        const visible = jobs.slice(0, 4);
        for (const job of visible) {
            const tile = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                style_class: job.isWaiting
                    ? 'agq-job-tile agq-job-tile-waiting'
                    : 'agq-job-tile',
                x_expand: true,
            });

            // Row 1: Environment badge + Title + Step count
            const top = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                style_class: 'agq-job-header',
                x_expand: true,
                y_align: Clutter.ActorAlign.CENTER,
            });
            top.add_child(makeLabel(
                job.envLabel,
                `agq-env-pill agq-env-${job.envClass}`,
                {ellipsize: false}
            ));
            top.add_child(makeLabel(job.title, 'agq-tile-title', {x_expand: true}));
            if (job.stepBadge) {
                top.add_child(makeLabel(
                    job.stepBadge,
                    job.isWaiting ? 'agq-mono-strong agq-tone-warn' : 'agq-meta-subtle',
                    {ellipsize: false}
                ));
            }
            tile.add_child(top);

            // Row 2: Live status dot + Current step description + Elapsed
            const stepRow = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                style_class: 'agq-job-step-row',
                x_expand: true,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const dotClass = job.isWaiting
                ? 'agq-dot-warn'
                : (job.envClass === 'cli'
                    ? 'agq-dot-good'
                    : (job.envClass === 'remote' ? 'agq-dot-teal' : 'agq-dot-primary'));
            stepRow.add_child(new St.Bin({
                style_class: `agq-status-dot ${dotClass}`,
                width: 7,
                height: 7,
                y_align: Clutter.ActorAlign.CENTER,
            }));
            stepRow.add_child(makeLabel(job.currentStep, 'agq-job-step-text', {x_expand: true}));
            if (job.elapsed)
                stepRow.add_child(makeLabel(job.elapsed, 'agq-meta-subtle', {ellipsize: false}));
            tile.add_child(stepRow);

            // Optional Row 3: Checklist step progress gauge
            if (typeof job.stepFraction === 'number') {
                tile.add_child(createPillGauge({
                    fraction: job.stepFraction,
                    tone: job.isWaiting ? 'warn' : (envGaugeTone[job.envClass] || 'primary'),
                    isDark,
                    height: 5,
                }));
            }

            // Optional Row 4: Subagents / background task info
            if (job.metaText) {
                tile.add_child(makeLabel(job.metaText, 'agq-meta-subtle'));
            }

            container.add_child(tile);
        }

        if (jobs.length > visible.length) {
            container.add_child(makeLabel(
                `+${jobs.length - visible.length} more active job(s)`,
                'agq-meta-subtle agq-section-heading-row'
            ));
        }

        return container;
    }

    _buildModelGroups(groups, isDark) {
        const container = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'agq-models-section',
            x_expand: true,
        });

        const headingRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-section-heading-row',
            x_expand: true,
        });
        headingRow.add_child(makeLabel('Model Quota Groups', 'agq-section-heading', {x_expand: true}));
        headingRow.add_child(makeLabel('Remaining', 'agq-section-heading', {ellipsize: false}));
        container.add_child(headingRow);

        for (const group of groups) {
            const tile = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                style_class: 'agq-tonal-tile',
                x_expand: true,
            });

            const top = new St.BoxLayout({
                orientation: Clutter.Orientation.HORIZONTAL,
                x_expand: true,
            });

            const left = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                x_expand: true,
            });
            left.add_child(makeLabel(group.name, 'agq-tile-title'));
            if (group.models)
                left.add_child(makeLabel(group.models, 'agq-tile-subtitle'));
            top.add_child(left);

            const tone = group.severity === 'danger'
                ? 'danger'
                : (group.severity === 'warn'
                    ? 'warn'
                    : (group.category === 'partner' ? 'partner' : 'primary'));

            const right = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                style_class: 'agq-tile-right',
                x_align: Clutter.ActorAlign.END,
            });
            const primaryRightTop = group.windowTag && group.windowTag !== 'Shared'
                ? `${group.windowTag} · ${group.statusLabel}`
                : group.statusLabel;
            right.add_child(makeLabel(
                primaryRightTop,
                `agq-mono-strong agq-tone-${tone}`,
                {ellipsize: false, x_align: Clutter.ActorAlign.END}
            ));
            right.add_child(makeLabel(
                group.resetShort,
                'agq-meta-subtle',
                {ellipsize: false, x_align: Clutter.ActorAlign.END}
            ));
            top.add_child(right);

            tile.add_child(top);
            tile.add_child(createPillGauge({
                fraction: (group.pct ?? 100) / 100,
                tone,
                isDark,
                height: 6,
            }));

            if (group.secondaryWindow) {
                const sec = group.secondaryWindow;
                const secTone = sec.severity === 'danger'
                    ? 'danger'
                    : (sec.severity === 'warn' ? 'warn' : 'good');
                const secRow = new St.BoxLayout({
                    orientation: Clutter.Orientation.HORIZONTAL,
                    style_class: 'agq-meta-row',
                    x_expand: true,
                });
                secRow.add_child(makeLabel(
                    `${sec.label} limit`,
                    'agq-meta-subtle',
                    {x_expand: true}
                ));
                const secRight = sec.resetShort && sec.resetShort !== '—'
                    ? `${sec.statusLabel} · ${sec.resetShort}`
                    : sec.statusLabel;
                secRow.add_child(makeLabel(
                    secRight,
                    `agq-meta-strong agq-tone-${secTone}`,
                    {ellipsize: false}
                ));
                tile.add_child(secRow);
                if (typeof sec.pct === 'number') {
                    tile.add_child(createPillGauge({
                        fraction: sec.pct / 100,
                        tone: secTone,
                        isDark,
                        height: 4,
                    }));
                }
            }

            container.add_child(tile);
        }

        return container;
    }

    _buildCreditsRow(credits) {
        const row = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-tonal-tile agq-credits-row',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });

        const left = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
        });

        const titleRow = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-title-row',
            y_align: Clutter.ActorAlign.CENTER,
        });
        titleRow.add_child(makeLabel(credits.title, 'agq-tile-title', {ellipsize: false}));
        if (credits.balanceLabel && credits.toggleable)
            titleRow.add_child(makeLabel(credits.balanceLabel, 'agq-credit-pill', {ellipsize: false}));
        left.add_child(titleRow);

        if (credits.subtitle)
            left.add_child(makeLabel(credits.subtitle, 'agq-tile-subtitle'));

        row.add_child(left);

        if (credits.toggleable) {
            const toggleBtn = new St.Button({
                style_class: credits.enabled ? 'agq-switch agq-switch-on' : 'agq-switch agq-switch-off',
                reactive: true,
                can_focus: true,
                accessible_name: 'Toggle AI credit overages',
                y_align: Clutter.ActorAlign.CENTER,
                child: new St.Bin({
                    style_class: 'agq-switch-thumb',
                    width: 18,
                    height: 18,
                    x_expand: true,
                    x_align: credits.enabled ? Clutter.ActorAlign.END : Clutter.ActorAlign.START,
                    y_align: Clutter.ActorAlign.CENTER,
                }),
            });
            toggleBtn.connect('clicked', () => this._onToggleOverage?.(!credits.enabled));
            row.add_child(toggleBtn);
        } else if (credits.balanceLabel) {
            row.add_child(makeLabel(
                credits.balanceLabel,
                'agq-chip agq-chip-good',
                {ellipsize: false, y_align: Clutter.ActorAlign.CENTER}
            ));
        }

        return row;
    }

    _buildFooter(vm, isSyncing) {
        const row = new St.BoxLayout({
            orientation: Clutter.Orientation.HORIZONTAL,
            style_class: 'agq-footer',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });

        const dotTone = vm.status === 'error'
            ? 'agq-dot-danger'
            : (vm.severity === 'warn' ? 'agq-dot-warn' : 'agq-dot-good');
        row.add_child(new St.Bin({
            style_class: `agq-status-dot ${dotTone}`,
            width: 7,
            height: 7,
            y_align: Clutter.ActorAlign.CENTER,
        }));

        row.add_child(makeLabel(
            isSyncing ? 'Running agy usage…' : vm.syncFooter,
            'agq-footer-text',
            {x_expand: true}
        ));

        const prefsBtn = new St.Button({
            style_class: 'agq-link-btn',
            reactive: true,
            can_focus: true,
            label: 'Settings',
        });
        prefsBtn.connect('clicked', () => this._onOpenPrefs?.());
        row.add_child(prefsBtn);

        return row;
    }

    destroy() {
        this.actor?.destroy();
        this.actor = null;
    }
}
