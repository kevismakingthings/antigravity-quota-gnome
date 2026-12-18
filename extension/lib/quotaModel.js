/**
 * Pure ES module for Antigravity quota normalization, live countdown math,
 * plan-aware view modeling, and interactive demo scenarios.
 *
 * Intentionally free of GNOME/GI imports so it can be unit-tested in Node.js
 * as well as imported directly by GNOME Shell 50 (GJS).
 */

const DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTH_NAMES = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
];

/**
 * Format a duration in seconds as a compact human countdown.
 * @param {number|null|undefined} seconds
 * @param {boolean} includeSecondsWhenShort
 * @returns {string}
 */
export function formatCountdown(seconds, includeSecondsWhenShort = false) {
    if (seconds === null || seconds === undefined || Number.isNaN(seconds))
        return '—';

    const clamped = Math.max(0, Math.floor(seconds));
    if (clamped === 0)
        return 'Resetting…';

    const days = Math.floor(clamped / 86400);
    const hours = Math.floor((clamped % 86400) / 3600);
    const mins = Math.floor((clamped % 3600) / 60);
    const secs = clamped % 60;

    if (days > 0)
        return hours > 0 ? `${days}d ${hours}h` : `${days}d`;
    if (hours > 0)
        return `${hours}h ${String(mins).padStart(2, '0')}m`;
    if (includeSecondsWhenShort && mins < 60)
        return `${mins}m ${String(secs).padStart(2, '0')}s`;
    return `${Math.max(1, mins)}m`;
}

/**
 * Format an ISO timestamp relative to `nowMs` in the user's local timezone.
 * Examples: "Today, 4:30 AM", "Tomorrow, 2:15 PM", "Mon, Dec 21 · 12:00 AM"
 * @param {string|null|undefined} isoString
 * @param {number} nowMs
 * @returns {string}
 */
export function formatResetTimestamp(isoString, nowMs = Date.now()) {
    if (!isoString)
        return '';

    const target = new Date(isoString);
    if (Number.isNaN(target.getTime()))
        return '';

    const now = new Date(nowMs);
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const startOfTarget = new Date(target.getFullYear(), target.getMonth(), target.getDate()).getTime();
    const dayDiff = Math.round((startOfTarget - startOfToday) / 86400000);

    const hours24 = target.getHours();
    const ampm = hours24 >= 12 ? 'PM' : 'AM';
    const hours12 = hours24 % 12 || 12;
    const mins = String(target.getMinutes()).padStart(2, '0');
    const timeStr = `${hours12}:${mins} ${ampm}`;

    if (dayDiff === 0)
        return `Today, ${timeStr}`;
    if (dayDiff === 1)
        return `Tomorrow, ${timeStr}`;

    const dayName = DAY_NAMES[target.getDay()];
    const monthName = MONTH_NAMES[target.getMonth()];
    return `${dayName}, ${monthName} ${target.getDate()} · ${timeStr}`;
}

/**
 * Format how fresh a sync timestamp is (e.g. "just now", "2m ago").
 * @param {string|null|undefined} isoString
 * @param {number} nowMs
 * @returns {string}
 */
export function formatRelativeAge(isoString, nowMs = Date.now()) {
    if (!isoString)
        return 'never';
    const ts = Date.parse(isoString);
    if (Number.isNaN(ts))
        return 'unknown';

    const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
    if (diffSec < 45)
        return 'just now';
    if (diffSec < 3600)
        return `${Math.floor(diffSec / 60)}m ago`;
    if (diffSec < 86400)
        return `${Math.floor(diffSec / 3600)}h ago`;
    return `${Math.floor(diffSec / 86400)}d ago`;
}

/**
 * Recompute live seconds remaining for a bucket using its ISO reset_time.
 * @param {object} bucket
 * @param {number} nowMs
 * @returns {number|null}
 */
export function computeLiveResetSeconds(bucket, nowMs = Date.now()) {
    if (!bucket)
        return null;
    if (bucket.reset_time) {
        const targetMs = Date.parse(bucket.reset_time);
        if (!Number.isNaN(targetMs))
            return Math.max(0, Math.floor((targetMs - nowMs) / 1000));
    }
    if (typeof bucket.reset_in_seconds === 'number')
        return Math.max(0, Math.floor(bucket.reset_in_seconds));
    return null;
}

/**
 * Determine severity tier from remaining percentage and threshold.
 * @param {number|null} pct
 * @param {number} warnThreshold
 * @returns {'healthy'|'warn'|'danger'}
 */
export function getSeverity(pct, warnThreshold = 20) {
    if (pct === null || pct === undefined)
        return 'healthy';
    if (pct <= 5)
        return 'danger';
    if (pct <= warnThreshold)
        return 'warn';
    return 'healthy';
}

const STALE_JOB_MS = 10 * 60 * 1000; // 10 minutes without heartbeat -> treat as inactive

/**
 * Format elapsed runtime from an ISO start timestamp (e.g. "45s", "3m", "1h 12m").
 * @param {string|null|undefined} isoString
 * @param {number} nowMs
 * @returns {string}
 */
export function formatElapsed(isoString, nowMs = Date.now()) {
    if (!isoString)
        return '';
    const start = Date.parse(isoString);
    if (Number.isNaN(start))
        return '';
    const sec = Math.max(0, Math.floor((nowMs - start) / 1000));
    if (sec < 60)
        return `${sec}s`;
    const mins = Math.floor(sec / 60);
    if (mins < 60)
        return `${mins}m`;
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return `${hours}h ${String(remMins).padStart(2, '0')}m`;
}

/**
 * Normalize raw job records from `jobs/*.json` into active Material 3 job tiles.
 * Filters out completed/stale jobs and sorts waiting jobs first, then newest.
 * @param {Array<object>} rawJobs
 * @param {number} nowMs
 * @returns {Array<object>}
 */
export function normalizeJobs(rawJobs, nowMs = Date.now()) {
    if (!Array.isArray(rawJobs))
        return [];

    const ENV_LABELS = {
        app: 'App',
        cli: 'CLI',
        ide: 'IDE',
        remote: 'Remote',
        acp: 'IDE Ext',
    };

    const active = [];
    for (const job of rawJobs) {
        if (!job || typeof job !== 'object')
            continue;
        const status = String(job.status || '').toLowerCase();
        if (status !== 'running' && status !== 'waiting')
            continue;

        const updatedMs = job.updated_at ? Date.parse(job.updated_at) : nowMs;
        if (!Number.isNaN(updatedMs) && (nowMs - updatedMs) > STALE_JOB_MS)
            continue;

        const envKey = String(job.environment || 'app').toLowerCase();
        const envClass = ENV_LABELS[envKey] ? envKey : 'app';
        const envLabel = String(job.environment_label || ENV_LABELS[envClass] || 'Antigravity');

        const prog = job.step_progress && typeof job.step_progress === 'object'
            ? job.step_progress
            : null;
        let stepBadge = '';
        let stepFraction = null;
        if (prog && typeof prog.total === 'number' && prog.total > 0) {
            const done = Math.max(0, Math.min(prog.total, Number(prog.completed || 0)));
            const inProg = Number(prog.in_progress || 0);
            const currentNum = inProg > 0 ? Math.min(prog.total, done + 1) : done;
            stepBadge = `Step ${currentNum}/${prog.total}`;
            stepFraction = Math.min(1, (done + (inProg > 0 ? 0.5 : 0)) / prog.total);
        } else if (typeof job.step_index === 'number' && job.step_index >= 0) {
            stepBadge = `Step ${job.step_index + 1}`;
        } else if (status === 'waiting') {
            stepBadge = 'Needs input';
        }

        const subCount = Number(job.active_subagents || 0);
        const bgCount = Number(job.background_tasks || 0);
        const extras = [];
        if (subCount > 0)
            extras.push(`+${subCount} subagent${subCount === 1 ? '' : 's'}`);
        if (bgCount > 0)
            extras.push(`${bgCount} bg task${bgCount === 1 ? '' : 's'}`);

        active.push({
            id: String(job.id || ''),
            envClass,
            envLabel,
            title: String(job.title || 'Antigravity Job'),
            currentStep: String(job.current_step || job.phase || 'Working…'),
            status,
            isWaiting: status === 'waiting',
            stepBadge,
            stepFraction,
            elapsed: formatElapsed(job.started_at || job.updated_at, nowMs),
            metaText: extras.join(' · '),
            updatedMs: Number.isNaN(updatedMs) ? 0 : updatedMs,
        });
    }

    active.sort((a, b) => {
        if (a.isWaiting !== b.isWaiting)
            return a.isWaiting ? -1 : 1;
        return b.updatedMs - a.updatedMs;
    });

    return active;
}

/**
 * Build a complete UI view-model from raw state.json data and active jobs.
 * @param {object|null} rawState
 * @param {object} options
 * @returns {object}
 */
export function buildViewModel(rawState, options = {}) {
    const nowMs = options.nowMs ?? Date.now();
    const warnThreshold = options.warnThreshold ?? 20;
    const includeSeconds = options.includeSeconds ?? false;
    const showJobsInTopBar = options.showJobsInTopBar ?? true;
    const activeJobs = normalizeJobs(options.jobs || [], nowMs);
    const waitingCount = activeJobs.filter(j => j.isWaiting).length;

    if (!rawState || typeof rawState !== 'object') {
        const jobSuffix = showJobsInTopBar && activeJobs.length > 0
            ? (waitingCount > 0 ? `${waitingCount} waiting` : `${activeJobs.length} running`)
            : 'Quota';
        return {
            status: 'no_data',
            sourceLabel: 'waiting for sync',
            planName: 'Antigravity',
            planKind: 'personal_pro',
            isWorkspace: false,
            isByok: false,
            email: '',
            severity: 'healthy',
            topBarText: jobSuffix,
            topBarDot: waitingCount > 0 ? 'warn' : (activeJobs.length > 0 ? 'good' : 'primary'),
            shortWindow: null,
            weeklyWindow: null,
            activeJobs,
            runningJobCount: activeJobs.length,
            waitingJobCount: waitingCount,
            modelGroups: [],
            credits: {
                visible: false,
                toggleable: false,
                enabled: false,
                balanceLabel: null,
                title: 'AI Credit Overages',
                subtitle: '',
            },
            alert: {
                tone: 'info',
                text: 'No quota snapshot yet. Click Refresh or run `agy usage` in a terminal.',
            },
            syncFooter: 'Not synced yet',
        };
    }

    const plan = rawState.plan || {};
    const account = rawState.account || {};
    const credits = rawState.credits || {};
    const buckets = Array.isArray(rawState.buckets) ? rawState.buckets : [];
    const isWorkspace = Boolean(plan.is_workspace);
    const isByok = Boolean(account.byok_active) || rawState.status === 'byok';

    // Enrich buckets with live countdowns
    const enriched = buckets.map(b => {
        const pct = typeof b.remaining_percent === 'number'
            ? Math.max(0, Math.min(100, Math.round(b.remaining_percent)))
            : (typeof b.remaining_fraction === 'number'
                ? Math.max(0, Math.min(100, Math.round(b.remaining_fraction * 100)))
                : null);
        const liveSec = computeLiveResetSeconds(b, nowMs);
        const severity = getSeverity(pct, warnThreshold);
        return {
            ...b,
            pct,
            liveResetSeconds: liveSec,
            countdown: formatCountdown(liveSec, includeSeconds),
            resetDateText: formatResetTimestamp(b.reset_time, nowMs),
            severity,
        };
    });

    // Separate short (5-hour) and weekly windows; prefer Gemini group as primary hero
    const fiveHourBuckets = enriched.filter(b => b.window === 'five_hour');
    const weeklyBuckets = enriched.filter(b => b.window === 'weekly');

    const pickPrimary = list => {
        if (!list.length)
            return null;
        const gemini = list.find(b => b.category === 'gemini');
        if (gemini)
            return gemini;
        // Otherwise pick the most constrained bucket
        return [...list].sort((a, b) => (a.pct ?? 100) - (b.pct ?? 100))[0];
    };

    const primaryShort = pickPrimary(fiveHourBuckets);
    const primaryWeekly = pickPrimary(weeklyBuckets);

    // Group buckets by clean model group label so NO model group (e.g. Claude / GPT)
    // is ever hidden just because another group has a 5-hour bucket.
    const isGenericWeekly = b =>
        b.window === 'weekly' &&
        /^(weekly(\s+rate)?\s+limit|weekly\s+quota|weekly)$/i.test(String(b.label || '').trim());
    const hasSpecificGroups = enriched.some(b => !isGenericWeekly(b));

    const groupedMap = new Map();
    for (const b of enriched) {
        if (hasSpecificGroups && primaryShort && isGenericWeekly(b))
            continue;
        const groupKey = String(b.label || b.id || 'Model Quota').trim().toLowerCase();
        if (!groupedMap.has(groupKey))
            groupedMap.set(groupKey, []);
        groupedMap.get(groupKey).push(b);
    }

    const modelGroups = [];
    for (const entries of groupedMap.values()) {
        const shortEntry = entries.find(e => e.window === 'five_hour') || null;
        const weeklyEntry = entries.find(e => e.window === 'weekly') || null;
        const primaryEntry = shortEntry || weeklyEntry || entries[0];
        const secondaryEntry = shortEntry && weeklyEntry ? weeklyEntry : null;

        const formatBucketValue = entry => {
            if (entry.status_label)
                return entry.status_label;
            if (entry.remaining_amount !== null && entry.remaining_amount !== undefined && entry.pct === null)
                return String(entry.remaining_amount);
            if (entry.pct !== null) {
                if (entry.remaining_amount !== null && entry.remaining_amount !== undefined)
                    return `${entry.pct}% (${entry.remaining_amount})`;
                return `${entry.pct}%`;
            }
            return 'Active';
        };

        const subParts = [];
        if (primaryEntry.models) {
            subParts.push(primaryEntry.models);
        } else if (primaryEntry.category === 'partner') {
            subParts.push('Claude · Partner models');
        } else if (primaryEntry.category === 'gemini') {
            subParts.push('Gemini 4 family');
        }

        if (secondaryEntry) {
            const wkVal = formatBucketValue(secondaryEntry);
            const wkReset = secondaryEntry.countdown !== '—' ? ` · ${secondaryEntry.countdown}` : '';
            subParts.push(`Weekly: ${wkVal}${wkReset}`);
        } else if (primaryEntry.window === 'weekly') {
            subParts.push('Weekly limit');
        } else if (primaryEntry.window === 'five_hour') {
            subParts.push('5-hour limit');
        }

        // Worst severity across the group's windows
        const groupSeverity = [primaryEntry, secondaryEntry]
            .filter(Boolean)
            .some(e => e.severity === 'danger')
            ? 'danger'
            : ([primaryEntry, secondaryEntry].filter(Boolean).some(e => e.severity === 'warn')
                ? 'warn'
                : 'healthy');

        const windowTag = primaryEntry.window === 'five_hour'
            ? '5-hour'
            : (primaryEntry.window === 'weekly'
                ? 'Weekly'
                : (primaryEntry.window === 'shared' ? 'Shared' : ''));

        const secondaryWindow = secondaryEntry
            ? {
                label: 'Weekly',
                pct: secondaryEntry.pct,
                statusLabel: formatBucketValue(secondaryEntry),
                resetShort: secondaryEntry.countdown,
                severity: secondaryEntry.severity,
            }
            : null;

        modelGroups.push({
            id: primaryEntry.id,
            name: primaryEntry.label || 'Model Quota',
            models: subParts.join(' · '),
            category: primaryEntry.category || 'gemini',
            windowTag,
            pct: primaryEntry.pct,
            statusLabel: formatBucketValue(primaryEntry),
            resetShort: primaryEntry.window === 'shared'
                ? (primaryEntry.reset_label || 'Shared tier')
                : primaryEntry.countdown,
            severity: groupSeverity,
            secondaryWindow,
        });
    }

    // Overall severity
    const lowestPct = enriched.reduce((min, b) => {
        if (b.pct === null)
            return min;
        return min === null ? b.pct : Math.min(min, b.pct);
    }, null);
    const severity = isWorkspace || isByok ? 'healthy' : getSeverity(lowestPct, warnThreshold);

    // Top-bar pill summary
    let topBarText = 'Antigravity';
    let topBarDot = 'primary';
    if (isByok) {
        topBarText = 'API Key';
        topBarDot = 'good';
    } else if (isWorkspace) {
        topBarText = plan.is_payg ? 'PAYG' : 'Team · Active';
        topBarDot = 'good';
    } else if (primaryShort && primaryShort.pct !== null) {
        topBarText = primaryShort.liveResetSeconds !== null
            ? `${primaryShort.pct}% · ${formatCountdown(primaryShort.liveResetSeconds, false)}`
            : `${primaryShort.pct}%`;
        topBarDot = severity === 'danger' ? 'danger' : (severity === 'warn' ? 'warn' : 'primary');
    } else if (primaryWeekly && primaryWeekly.pct !== null) {
        topBarText = `${primaryWeekly.pct}% · ${formatCountdown(primaryWeekly.liveResetSeconds, false)}`;
        topBarDot = severity === 'danger' ? 'danger' : (severity === 'warn' ? 'warn' : 'primary');
    } else if (rawState.status === 'error') {
        topBarText = 'Sync err';
        topBarDot = 'danger';
    }

    if (showJobsInTopBar && activeJobs.length > 0) {
        const basePct = primaryShort?.pct ?? primaryWeekly?.pct;
        const jobTag = waitingCount > 0
            ? `${waitingCount} waiting`
            : `${activeJobs.length} running`;
        if (basePct !== null && basePct !== undefined && !isWorkspace && !isByok)
            topBarText = `${basePct}% · ${jobTag}`;
        else
            topBarText = `${topBarText} · ${jobTag}`;

        if (waitingCount > 0 && topBarDot !== 'danger')
            topBarDot = 'warn';
    }

    // Alert banner logic
    let alert = null;
    if (rawState.status === 'error' && rawState.error) {
        alert = {tone: 'danger', text: rawState.error};
    } else if (rawState.status === 'stale' && rawState.error) {
        alert = {tone: 'warn', text: `Showing cached quota · ${rawState.error}`};
    } else if (!isWorkspace && !isByok && primaryShort && primaryShort.pct !== null && primaryShort.pct <= warnThreshold) {
        const overageOn = Boolean(credits.overages_enabled);
        alert = {
            tone: overageOn ? 'warn' : 'danger',
            text: overageOn
                ? `${primaryShort.label} is at ${primaryShort.pct}%. AI Credit overages will cover requests until ${primaryShort.resetDateText || primaryShort.countdown}.`
                : `${primaryShort.label} is at ${primaryShort.pct}%. AI Credit overages are off — resets ${primaryShort.resetDateText || `in ${primaryShort.countdown}`}.`,
        };
    }

    // Credits row
    const hasCreditBalance = credits.balance !== null && credits.balance !== undefined;
    const balanceLabel = hasCreditBalance ? `${credits.balance} cr` : null;
    const creditsVm = isWorkspace
        ? {
            visible: true,
            toggleable: false,
            enabled: true,
            balanceLabel: plan.is_payg ? 'PAYG Active' : 'Admin Managed',
            title: 'Workspace AI Credits',
            subtitle: 'Managed in Gemini Admin Console',
        }
        : {
            visible: !isByok,
            toggleable: true,
            enabled: Boolean(credits.overages_enabled),
            balanceLabel,
            title: 'AI Credit Overages',
            subtitle: credits.overages_enabled
                ? (hasCreditBalance ? `${credits.balance} Google One credits ready` : 'Auto-fallback enabled when quota hits 0%')
                : 'Off · waits for baseline quota reset',
        };

    const sourceNames = {
        statusline: 'agy statusLine',
        agy_usage: 'agy usage',
        demo: 'Demo preview',
    };
    const srcLabel = sourceNames[rawState.source] || rawState.source || 'sync';
    const age = formatRelativeAge(rawState.updated_at, nowMs);
    const syncFooter = rawState.source === 'demo'
        ? 'Demo preview · disable in Preferences for live agy data'
        : `Synced via ${srcLabel} · ${age}`;

    return {
        status: rawState.status || 'ok',
        source: rawState.source || 'agy_usage',
        planName: plan.name || 'Google AI Plan',
        planKind: plan.kind || 'personal_pro',
        isWorkspace,
        isPayg: Boolean(plan.is_payg),
        isByok,
        email: account.email || '',
        severity,
        topBarText,
        topBarDot,
        shortWindow: primaryShort,
        weeklyWindow: primaryWeekly,
        activeJobs,
        runningJobCount: activeJobs.length,
        waitingJobCount: waitingCount,
        workspaceNote: rawState.workspace_note || (plan.is_payg
            ? 'Workspace Pay-As-You-Go · Usage billed per token via organization AI credits.'
            : 'Gemini Teams Quota · Per-seat baseline shared across Gemini for business & Antigravity.'),
        workspaceCycle: rawState.workspace_cycle || 'No consumer 5h / weekly caps',
        modelGroups,
        credits: creditsVm,
        alert,
        syncFooter,
    };
}

/**
 * Built-in Demo Mode presets so users can preview every Material 3 state on
 * Ubuntu 26.04 immediately, even before signing into `agy`.
 * @param {'pro'|'low'|'ultra'|'team'} scenario
 * @param {number} nowMs
 * @returns {object}
 */
export function getDemoState(scenario = 'pro', nowMs = Date.now()) {
    const isoPlus = sec => new Date(nowMs + sec * 1000).toISOString();

    if (scenario === 'low') {
        return {
            schema_version: 1,
            status: 'ok',
            source: 'demo',
            updated_at: new Date(nowMs).toISOString(),
            account: {email: 'alex.dev@gmail.com', byok_active: false},
            plan: {name: 'Google AI Pro', kind: 'personal_pro', is_workspace: false, is_payg: false},
            buckets: [
                {
                    id: 'gemini_5h',
                    label: 'Gemini 4 Family',
                    models: 'Neon · Carbon · Hydrogen',
                    category: 'gemini',
                    window: 'five_hour',
                    remaining_fraction: 0.09,
                    remaining_percent: 9,
                    reset_time: isoPlus(42 * 60 + 18),
                    reset_in_seconds: 42 * 60 + 18,
                },
                {
                    id: 'partner_5h',
                    label: 'Partner Models',
                    models: 'Claude · GPT (paid tier)',
                    category: 'partner',
                    window: 'five_hour',
                    remaining_fraction: 0.18,
                    remaining_percent: 18,
                    reset_time: isoPlus(42 * 60 + 18),
                    reset_in_seconds: 42 * 60 + 18,
                },
                {
                    id: 'gemini_weekly',
                    label: 'Weekly Rate Limit',
                    models: 'Shared across model groups',
                    category: 'gemini',
                    window: 'weekly',
                    remaining_fraction: 0.24,
                    remaining_percent: 24,
                    reset_time: isoPlus(4 * 86400 + 22 * 3600),
                    reset_in_seconds: 4 * 86400 + 22 * 3600,
                },
            ],
            credits: {balance: 86, overages_enabled: true},
        };
    }

    if (scenario === 'ultra') {
        return {
            schema_version: 1,
            status: 'ok',
            source: 'demo',
            updated_at: new Date(nowMs).toISOString(),
            account: {email: 'alex.dev@gmail.com', byok_active: false},
            plan: {name: 'Google AI Ultra 20×', kind: 'personal_ultra', is_workspace: false, is_payg: false},
            buckets: [
                {
                    id: 'gemini_5h',
                    label: 'Gemini 4 Frontier',
                    models: 'Neon (xhigh) · Carbon · Orchestrator',
                    category: 'gemini',
                    window: 'five_hour',
                    remaining_fraction: 0.92,
                    remaining_percent: 92,
                    reset_time: isoPlus(4 * 3600 + 38 * 60),
                    reset_in_seconds: 4 * 3600 + 38 * 60,
                },
                {
                    id: 'partner_5h',
                    label: 'Partner Models',
                    models: 'Claude · GPT (full Ultra access)',
                    category: 'partner',
                    window: 'five_hour',
                    remaining_fraction: 0.95,
                    remaining_percent: 95,
                    reset_time: isoPlus(4 * 3600 + 38 * 60),
                    reset_in_seconds: 4 * 3600 + 38 * 60,
                },
                {
                    id: 'gemini_weekly',
                    label: 'Weekly Rate Limit',
                    models: '20× Ultra headroom',
                    category: 'gemini',
                    window: 'weekly',
                    remaining_fraction: 0.88,
                    remaining_percent: 88,
                    reset_time: isoPlus(5 * 86400 + 22 * 3600),
                    reset_in_seconds: 5 * 86400 + 22 * 3600,
                },
            ],
            credits: {balance: 1240, overages_enabled: true},
        };
    }

    if (scenario === 'team') {
        return {
            schema_version: 1,
            status: 'ok',
            source: 'demo',
            updated_at: new Date(nowMs).toISOString(),
            account: {email: 'alex@acme-corp.io', byok_active: false},
            plan: {name: 'Team Premium', kind: 'workspace_team', is_workspace: true, is_payg: false},
            workspace_note: 'Gemini Teams Quota · 5× Team Standard per-seat entitlement shared across Gemini for business & Antigravity.',
            workspace_cycle: 'No consumer 5h / weekly caps · Org cycle',
            buckets: [
                {
                    id: 'team_gemini',
                    label: 'Included Gemini Seat Quota',
                    models: 'Gemini 4 Neon · Carbon · Hydrogen',
                    category: 'gemini',
                    window: 'shared',
                    remaining_fraction: 0.82,
                    remaining_percent: 82,
                    status_label: 'Healthy · Active',
                    reset_label: 'Shared tier',
                },
                {
                    id: 'team_partner',
                    label: 'Third-Party Models (Org PAYG)',
                    models: 'Enabled by Workspace admin · API billed',
                    category: 'partner',
                    window: 'shared',
                    remaining_fraction: 1.0,
                    remaining_percent: 100,
                    status_label: 'PAYG Ready',
                    reset_label: 'No 5h cap',
                },
            ],
            credits: {balance: null, overages_enabled: true},
        };
    }

    // Default: Google AI Pro (Healthy)
    return {
        schema_version: 1,
        status: 'ok',
        source: 'demo',
        updated_at: new Date(nowMs).toISOString(),
        account: {email: 'alex.dev@gmail.com', byok_active: false},
        plan: {name: 'Google AI Pro', kind: 'personal_pro', is_workspace: false, is_payg: false},
        buckets: [
            {
                id: 'gemini_5h',
                label: 'Gemini 4 Family',
                models: 'Neon · Carbon · Hydrogen',
                category: 'gemini',
                window: 'five_hour',
                remaining_fraction: 0.76,
                remaining_percent: 76,
                reset_time: isoPlus(3 * 3600 + 14 * 60),
                reset_in_seconds: 3 * 3600 + 14 * 60,
            },
            {
                id: 'partner_5h',
                label: 'Partner Models',
                models: 'Claude · GPT (paid tier)',
                category: 'partner',
                window: 'five_hour',
                remaining_fraction: 0.84,
                remaining_percent: 84,
                reset_time: isoPlus(4 * 3600 + 2 * 60),
                reset_in_seconds: 4 * 3600 + 2 * 60,
            },
            {
                id: 'gemini_weekly',
                label: 'Weekly Rate Limit',
                models: 'Shared across model groups',
                category: 'gemini',
                window: 'weekly',
                remaining_fraction: 0.62,
                remaining_percent: 62,
                reset_time: isoPlus(4 * 86400 + 22 * 3600),
                reset_in_seconds: 4 * 86400 + 22 * 3600,
            },
        ],
        credits: {balance: 142, overages_enabled: true},
    };
}

/**
 * Simulated running jobs across environments for Demo Mode preview.
 * @param {'pro'|'low'|'ultra'|'team'} scenario
 * @param {number} nowMs
 * @returns {Array<object>}
 */
export function getDemoJobs(scenario = 'pro', nowMs = Date.now()) {
    const isoAgo = sec => new Date(nowMs - sec * 1000).toISOString();

    if (scenario === 'low') {
        return [
            {
                id: 'demo-cli-1',
                environment: 'cli',
                environment_label: 'CLI',
                title: 'antigravity-quota-gnome',
                status: 'waiting',
                phase: 'Waiting for approval',
                current_step: 'Waiting for permission to run git push',
                step_progress: {completed: 4, total: 5, in_progress: 1},
                started_at: isoAgo(4 * 60 + 12),
                updated_at: isoAgo(5),
            },
        ];
    }

    if (scenario === 'ultra') {
        return [
            {
                id: 'demo-remote-1',
                environment: 'remote',
                environment_label: 'Remote',
                title: 'kbsp_studio — Migrate API routes',
                status: 'running',
                phase: 'Running tool',
                current_step: 'Running integration test suite',
                step_progress: {completed: 4, total: 6, in_progress: 1},
                active_subagents: 2,
                started_at: isoAgo(7 * 60 + 20),
                updated_at: isoAgo(2),
            },
            {
                id: 'demo-ide-1',
                environment: 'ide',
                environment_label: 'IDE',
                title: 'kev-bot.me — Refresh landing UI',
                status: 'running',
                phase: 'Working',
                current_step: 'Updating responsive grid layout',
                step_progress: {completed: 2, total: 4, in_progress: 1},
                started_at: isoAgo(2 * 60 + 5),
                updated_at: isoAgo(4),
            },
        ];
    }

    if (scenario === 'team') {
        return [
            {
                id: 'demo-app-team',
                environment: 'app',
                environment_label: 'App',
                title: 'payments-service — Audit webhook retries',
                status: 'running',
                phase: 'Working',
                current_step: 'Verifying idempotency keys across handlers',
                step_progress: {completed: 3, total: 5, in_progress: 1},
                active_subagents: 1,
                started_at: isoAgo(5 * 60 + 40),
                updated_at: isoAgo(3),
            },
        ];
    }

    return [
        {
            id: 'demo-app-1',
            environment: 'app',
            environment_label: 'App',
            title: 'antigravity-quota-gnome',
            status: 'running',
            phase: 'Working',
            current_step: 'Adding cross-environment live jobs panel',
            step_progress: {completed: 3, total: 6, in_progress: 1},
            started_at: isoAgo(3 * 60 + 18),
            updated_at: isoAgo(2),
        },
        {
            id: 'demo-cli-2',
            environment: 'cli',
            environment_label: 'CLI',
            title: 'kbsp_studio',
            status: 'running',
            phase: 'Running tool',
            current_step: 'Running unit tests (npm test)',
            step_progress: {completed: 2, total: 4, in_progress: 1},
            active_subagents: 1,
            started_at: isoAgo(1 * 60 + 45),
            updated_at: isoAgo(6),
        },
    ];
}
