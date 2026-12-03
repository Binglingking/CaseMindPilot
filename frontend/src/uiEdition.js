const KEY = 'casemind.uiEdition';

export function getUiEdition(storage) {
  try { return (storage ?? globalThis.localStorage).getItem(KEY) === 'classic' ? 'classic' : 'aurora'; }
  catch { return 'aurora'; }
}

export function getActiveUiEdition() {
  return globalThis.document?.body?.dataset.uiEdition || getUiEdition();
}

export function setUiEdition(edition, storage) {
  if (edition !== 'classic' && edition !== 'aurora') return false;
  try {
    (storage ?? globalThis.localStorage).setItem(KEY, edition);
    return true;
  } catch { return false; }
}
