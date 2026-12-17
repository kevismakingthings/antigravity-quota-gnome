import assert from 'node:assert/strict';
import test from 'node:test';

import {
    buildViewModel,
    computeLiveResetSeconds,
    formatCountdown,
    formatRelativeAge,
    getDemoState,
    getSeverity,
} from '../extension/lib/quotaModel.js';

const NOW_MS = Date.parse('2026-12-16T09:30:00Z');

test('formatCountdown handles days, hours, minutes, seconds, and zero', () => {
    assert.equal(formatCountdown(0), 'Resetting…');
    assert.equal(formatCountdown(45, true), '0m 45s');
    assert.equal(formatCountdown(42 * 60 + 8, true), '42m 08s');
    assert.equal(formatCountdown(42 * 60 + 8, false), '42m');
    assert.equal(formatCountdown(3 * 3600 + 14 * 60), '3h 14m');
    assert.equal(formatCountdown(4 * 86400 + 22 * 3600), '4d 22h');
    assert.equal(formatCountdown(null), '—');
});

test('formatRelativeAge formats recent and older sync timestamps', () => {
    assert.equal(formatRelativeAge('2026-12-16T09:29:45Z', NOW_MS), 'just now');
    assert.equal(formatRelativeAge('2026-12-16T09:25:00Z', NOW_MS), '5m ago');
    assert.equal(formatRelativeAge('2026-12-16T07:30:00Z', NOW_MS), '2h ago');
});

test('computeLiveResetSeconds recalculates from ISO timestamp', () => {
    const bucket = {
        reset_time: '2026-12-16T10:00:00Z',
        reset_in_seconds: 9999,
    };
    assert.equal(computeLiveResetSeconds(bucket, NOW_MS), 1800);
});

test('getSeverity maps percentage against custom warning threshold', () => {
    assert.equal(getSeverity(76, 20), 'healthy');
    assert.equal(getSeverity(18, 20), 'warn');
    assert.equal(getSeverity(4, 20), 'danger');
});

test('buildViewModel renders Google AI Pro healthy state accurately', () => {
    const state = getDemoState('pro', NOW_MS);
    const vm = buildViewModel(state, {nowMs: NOW_MS, warnThreshold: 20});

    assert.equal(vm.planName, 'Google AI Pro');
    assert.equal(vm.isWorkspace, false);
    assert.equal(vm.severity, 'healthy');
    assert.equal(vm.topBarText, '76% · 3h 14m');
    assert.equal(vm.shortWindow.pct, 76);
    assert.equal(vm.weeklyWindow.pct, 62);
    assert.equal(vm.modelGroups.length, 2);
    assert.equal(vm.alert, null);
    assert.equal(vm.credits.toggleable, true);
    assert.equal(vm.credits.enabled, true);
});

test('buildViewModel renders low-quota warning alert and dot color', () => {
    const state = getDemoState('low', NOW_MS);
    const vm = buildViewModel(state, {nowMs: NOW_MS, warnThreshold: 20});

    assert.equal(vm.severity, 'warn');
    assert.equal(vm.topBarDot, 'warn');
    assert.ok(vm.alert);
    assert.equal(vm.alert.tone, 'warn');
    assert.match(vm.alert.text, /9%/);
});

test('buildViewModel adapts Workspace Team Premium without consumer 5h timers', () => {
    const state = getDemoState('team', NOW_MS);
    const vm = buildViewModel(state, {nowMs: NOW_MS});

    assert.equal(vm.isWorkspace, true);
    assert.equal(vm.topBarText, 'Team · Active');
    assert.equal(vm.topBarDot, 'good');
    assert.equal(vm.credits.toggleable, false);
    assert.equal(vm.credits.title, 'Workspace AI Credits');
});

test('buildViewModel handles null state gracefully', () => {
    const vm = buildViewModel(null, {nowMs: NOW_MS});
    assert.equal(vm.status, 'no_data');
    assert.ok(vm.alert);
});

test('GNOME 50 extension source avoids invalid St props and unsupported CSS', async () => {
    const fs = await import('node:fs');
    const cardSrc = fs.readFileSync(new URL('../extension/lib/cardRenderer.js', import.meta.url), 'utf8');
    const extSrc = fs.readFileSync(new URL('../extension/extension.js', import.meta.url), 'utf8');
    const cssSrc = fs.readFileSync(new URL('../extension/stylesheet.css', import.meta.url), 'utf8');

    assert.doesNotMatch(cardSrc, /\bvertical\s*:\s*true\b/);
    assert.doesNotMatch(extSrc, /\bvertical\s*:\s*true\b/);
    assert.match(cardSrc, /const\s*\{\s*wrap\s*=\s*false,\s*ellipsize\s*=\s*true,\s*\.\.\.actorProps\s*\}/);
    assert.match(extSrc, /icon_size\s*:\s*14/);
    assert.doesNotMatch(cssSrc, /\bline-height\s*:/);
    assert.doesNotMatch(cssSrc, /\bfont-feature-settings\s*:/);
    assert.doesNotMatch(cssSrc, /\bopacity\s*:/);
});
