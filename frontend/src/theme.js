// bug单#10 主题设置 —— localStorage 持久化 + body[data-theme] 应用
import { getActiveUiEdition } from './uiEdition.js';

const THEME_KEY = 'casemind.theme';
const CLASSIC_THEME_KEY = 'casemind.theme.classic';

export const THEMES = [
  { key: 'dawniris', label: '曙光 · 浅蓝紫' },
  { key: 'starry', label: '星夜紫' },
  { key: 'rockblue', label: '墨岩蔚蓝' },
  { key: 'deepsea', label: '深海琥珀' },
];

export const CLASSIC_THEMES = [
  { key: 'starry', label: '星夜紫 · 默认' },
  { key: 'rockblue', label: '墨岩蔚蓝' },
  { key: 'deepsea', label: '深海琥珀' },
  { key: 'dawniris', label: '曙光鸢尾' },
];

export function getTheme() {
  const classic = getActiveUiEdition() === 'classic';
  const fallback = classic ? 'starry' : 'dawniris';
  try {
    const stored = localStorage.getItem(classic ? CLASSIC_THEME_KEY : THEME_KEY);
    return THEMES.some(theme => theme.key === stored) ? stored : fallback;
  } catch {
    return fallback;
  }
}

export function applyTheme(key) {
  if (key === 'starry') delete document.body.dataset.theme; // 默认走 :root
  else document.body.dataset.theme = key;
  refreshFavicon();
}

// 页签 favicon 跟随主题：静态 /favicon.svg 读不到 localStorage 主题，
// 这里按当前主题的 --c-primary / --c-primary-deep 渐变底实时重绘图标（字形=字标C+节点，方案D）。
// 静态文件仍保留星夜紫版本作为 JS 生效前的初始兜底。
export function refreshFavicon() {
  if (typeof document === 'undefined') return;
  const cs = getComputedStyle(document.body);
  const primary = (cs.getPropertyValue('--c-primary') || '').trim() || '#cfbcff';
  const deep = (cs.getPropertyValue('--c-primary-deep') || '').trim() || '#6750a4';
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">' +
    `<stop offset="0" stop-color="${primary}"/><stop offset="1" stop-color="${deep}"/>` +
    '</linearGradient></defs>' +
    '<rect width="64" height="64" rx="15" fill="url(#g)"/>' +
    '<path d="M41.3 20.9 A14.5 14.5 0 1 0 41.3 43.1" fill="none" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>' +
    '<circle cx="51" cy="32" r="5" fill="#ffffff"/>' +
    '</svg>';
  const href = 'data:image/svg+xml,' + encodeURIComponent(svg);
  let link = document.querySelector('link[rel="icon"][type="image/svg+xml"]');
  if (!link) {
    link = document.createElement('link');
    link.rel = 'icon';
    link.type = 'image/svg+xml';
    document.head.appendChild(link);
  }
  link.href = href;
}

export function setTheme(key) {
  try { localStorage.setItem(getActiveUiEdition() === 'classic' ? CLASSIC_THEME_KEY : THEME_KEY, key); } catch { /* ignore */ }
  applyTheme(key);
}
