import { DEFAULT_TOOLS, SHORTCUT_BY_ID, TOOL_BY_ID, TOOL_GROUPS, WIDGET_BY_ID } from './catalog.js';

const KEY = 'casemind.workbench.v1';

export function defaultPreferences() {
  return {
    widgets: ['knowledge', 'recent-runs', 'shortcuts'],
    tools: [...DEFAULT_TOOLS],
    shortcuts: ['executions', 'web-new', 'projects', 'web-record', 'scenario-new', 'reports'],
  };
}

function knownOrder(values, known, fallback) {
  if (!Array.isArray(values)) return fallback;
  return [...new Set(values.filter(id => known.has(id)))];
}

export function normalizePreferences(value) {
  const defaults = defaultPreferences();
  const widgets = knownOrder(value?.widgets, WIDGET_BY_ID, defaults.widgets);
  const shortcuts = knownOrder(value?.shortcuts, SHORTCUT_BY_ID, defaults.shortcuts);
  // Existing layouts had navigation links only. Carry their choices into the new work area once.
  const legacy = Array.isArray(value?.widgets) && !Object.hasOwn(value, 'tools');
  const previousTools = shortcuts.filter(id => TOOL_BY_ID.has(id));
  return {
    widgets: legacy && widgets.length ? ['knowledge', ...widgets.filter(id => id !== 'knowledge')] : widgets,
    tools: knownOrder(value?.tools, TOOL_BY_ID, [...new Set([...previousTools, ...defaults.tools])]),
    shortcuts,
  };
}

export function readWorkbenchPreferences(storage) {
  try { return normalizePreferences(JSON.parse((storage ?? globalThis.localStorage).getItem(KEY))); }
  catch { return defaultPreferences(); }
}

export function saveWorkbenchPreferences(value, storage) {
  try {
    (storage ?? globalThis.localStorage).setItem(KEY, JSON.stringify(normalizePreferences(value)));
    return true;
  } catch { return false; }
}

export function toggleEntry(order, id, enabled) {
  if (!enabled) return order.filter(value => value !== id);
  return order.includes(id) ? order : [...order, id];
}

export function moveEntry(order, id, direction, group = () => true) {
  const index = order.indexOf(id);
  if (index < 0 || ![-1, 1].includes(direction)) return order;
  let target = index + direction;
  while (target >= 0 && target < order.length && !group(order[target])) target += direction;
  if (target < 0 || target >= order.length) return order;
  const next = [...order];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

export function visibleWorkspaces(preferences, flags) {
  const layout = { top: [], main: [], side: [] };
  for (const id of preferences.widgets) {
    const widget = WIDGET_BY_ID.get(id);
    if (widget && (!widget.flag || flags?.[widget.flag])) layout[widget.slot].push(id);
  }
  const shortcuts = layout.side.includes('shortcuts') ? preferences.shortcuts : [];
  const featured = layout.top.includes('welcome') ? shortcuts.slice(0, 2) : [];
  return { ...layout, featured, quick: shortcuts.slice(featured.length) };
}

export function orderedToolGroups(tools) {
  const pinned = new Map();
  for (const id of tools) {
    const tool = TOOL_BY_ID.get(id);
    if (!tool) continue;
    if (!pinned.has(tool.group)) pinned.set(tool.group, []);
    pinned.get(tool.group).push(tool);
  }
  const order = new Set([...pinned.keys(), ...TOOL_GROUPS.map(group => group.id)]);
  return [...order].map(id => ({ ...TOOL_GROUPS.find(group => group.id === id), pinned: pinned.get(id) || [] }));
}

export function moveToolGroup(tools, id, direction) {
  const groups = orderedToolGroups(tools).filter(group => group.pinned.length);
  const order = groups.map(group => group.id);
  const next = moveEntry(order, id, direction);
  if (next === order) return tools;
  return next.flatMap(groupId => groups.find(group => group.id === groupId).pinned.map(tool => tool.id));
}
