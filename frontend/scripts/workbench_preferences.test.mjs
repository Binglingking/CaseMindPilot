import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_TOOLS, KNOWLEDGE_SHORTCUTS, SHORTCUTS, SHORTCUT_BY_ID, WIDGET_BY_ID, shortcutDestination } from '../src/workbench/catalog.js';
import { defaultPreferences, moveEntry, moveToolGroup, orderedToolGroups, normalizePreferences, readWorkbenchPreferences, saveWorkbenchPreferences, toggleEntry, visibleWorkspaces } from '../src/workbench/preferences.js';

test('restores defaults and preserves deliberately empty preferences', () => {
  assert.deepEqual(readWorkbenchPreferences({ getItem: () => '{broken' }), defaultPreferences());
  assert.deepEqual(normalizePreferences({ widgets: [], shortcuts: [], tools: [] }), { widgets: [], shortcuts: [], tools: [] });
});

test('keeps saved selections in order and ignores unknown or duplicate entries', () => {
  const fields = new Map();
  const storage = { getItem: key => fields.get(key), setItem: (key, value) => fields.set(key, value) };
  assert.equal(saveWorkbenchPreferences({ widgets: ['metrics', 'unknown', 'shortcuts', 'metrics'], shortcuts: ['upload-docs', 'memory-build'], tools: ['ai-review', 'invalid', 'ai-review'] }, storage), true);
  assert.deepEqual(readWorkbenchPreferences(storage), { widgets: ['metrics', 'shortcuts'], shortcuts: ['upload-docs', 'memory-build'], tools: ['ai-review'] });
  assert.equal(saveWorkbenchPreferences(defaultPreferences(), { setItem: () => { throw Error('blocked'); } }), false);
});

test('reorders only among the designated group and toggles without duplicates', () => {
  const order = ['recent-runs', 'assistant', 'risk'];
  const main = id => WIDGET_BY_ID.get(id)?.slot === 'main';
  assert.deepEqual(moveEntry(order, 'risk', -1, main), ['risk', 'assistant', 'recent-runs']);
  assert.equal(moveEntry(order, 'recent-runs', -1, main), order);
  assert.equal(toggleEntry(order, 'risk', true), order);
  assert.deepEqual(toggleEntry(order, 'risk', false), ['recent-runs', 'assistant']);
});

test('hidden shortcuts are not featured and an unavailable risk module stays configured', () => {
  const prefs = { widgets: ['welcome', 'risk'], shortcuts: ['memory-build', 'ai-testcase'] };
  assert.deepEqual(visibleWorkspaces(prefs, {}), { top: ['welcome'], main: [], side: [], featured: [], quick: [] });
  assert.deepEqual(visibleWorkspaces(prefs, { enable_atp_risk_driven: true }).main, ['risk']);
  const withShortcuts = { ...prefs, widgets: ['shortcuts'] };
  assert.deepEqual(visibleWorkspaces(withShortcuts, {}).quick, prefs.shortcuts);
});

test('recommended knowledge items use the existing guarded destinations', () => {
  assert.equal(SHORTCUT_BY_ID.size, SHORTCUTS.length);
  assert.deepEqual(KNOWLEDGE_SHORTCUTS.map(id => SHORTCUT_BY_ID.get(id).to), ['/folders', '/memory', '/chat', '/results']);
  for (const id of KNOWLEDGE_SHORTCUTS) {
    const item = SHORTCUT_BY_ID.get(id);
    assert.deepEqual(shortcutDestination(item, ''), { to: '/projects' });
    assert.deepEqual(shortcutDestination(item, 'active-project'), { to: item.to, state: item.state });
  }
});

test('upgrades old layouts once and keeps intentionally hidden work areas hidden', () => {
  const upgraded = normalizePreferences({ widgets: ['metrics', 'shortcuts'], shortcuts: ['ai-mindmap', 'reports'] });
  assert.deepEqual(upgraded.widgets, ['knowledge', 'metrics', 'shortcuts']);
  assert.deepEqual(upgraded.shortcuts, ['ai-mindmap', 'reports']);
  assert.deepEqual(upgraded.tools, ['ai-mindmap', ...DEFAULT_TOOLS]);
  assert.deepEqual(normalizePreferences(upgraded), upgraded);
  assert.deepEqual(normalizePreferences({ widgets: [], shortcuts: [] }).widgets, []);
  assert.deepEqual(normalizePreferences({ ...upgraded, widgets: ['metrics'], tools: [] }).tools, []);
  assert.deepEqual(normalizePreferences({ ...upgraded, widgets: ['metrics'] }).widgets, ['metrics']);
});

test('takes module and tool order from pins; moving a module keeps its tools together', () => {
  const pins = ['ai-review', 'upload-docs', 'ai-chat', 'register-folder', 'results-cases'];
  assert.deepEqual(orderedToolGroups(pins).map(group => group.id), ['chat', 'folders', 'results', 'memory']);
  assert.equal(moveToolGroup(pins, 'chat', -1), pins);
  assert.deepEqual(moveToolGroup(pins, 'folders', -1), ['upload-docs', 'register-folder', 'ai-review', 'ai-chat', 'results-cases']);
});
