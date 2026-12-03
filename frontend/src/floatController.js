// 全局任务浮窗控制器（bug单#22）
//
// 职责：
//   - 画中画（Document Picture-in-Picture）窗口生命周期：打开/关闭；
//   - 窗口为完整任务列表（默认 380×520，手动经顶栏「浮窗」按钮开关），
//     记住用户上次手动调整的窗口尺寸（bug单#25）；
//   - 任务完成系统通知绑定。
//
// 说明：画中画窗口是真实 OS 窗口（系统边框 + 最小 240×52，不支持透明/无边框），
// 缩略圆标形态经用户验收后撤销——「任务开始自动弹出 + 缩略/完整切换」仅保留在
// 平台内 GlobalProgress 的圆形浮标上（见 GlobalProgress.jsx / CompactTaskBadge.jsx）。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { subscribeTasks } from './taskCenter.js';
import FloatTaskList from './components/FloatContent.jsx';

export const PIP_FULL_SIZE = { width: 380, height: 520 };

// 尺寸记忆（bug单#25）：用户拖拽调整画中画窗口大小后保存，下次打开沿用
const PIP_SIZE_KEY = 'casemind.pipSize';
const PIP_MIN = { width: 240, height: 52 };      // Chrome 桌面端画中画窗口最小尺寸
const PIP_MAX = { width: 1600, height: 1200 };

function loadSavedSize() {
  try {
    const s = JSON.parse(localStorage.getItem(PIP_SIZE_KEY) || 'null');
    if (!s || !Number.isFinite(s.width) || !Number.isFinite(s.height)) return null;
    return {
      width: Math.min(PIP_MAX.width, Math.max(PIP_MIN.width, Math.round(s.width))),
      height: Math.min(PIP_MAX.height, Math.max(PIP_MIN.height, Math.round(s.height))),
    };
  } catch { return null; }
}

let sizeSaveTimer = null;

function bindSizePersistence(win) {
  win.addEventListener('resize', () => {
    clearTimeout(sizeSaveTimer);
    sizeSaveTimer = setTimeout(() => {
      try {
        localStorage.setItem(PIP_SIZE_KEY, JSON.stringify({
          width: win.innerWidth, height: win.innerHeight,
        }));
      } catch { /* 存储不可用则忽略 */ }
    }, 300);
  });
}

let pipWin = null;
let pipRoot = null;
let openState = false;
const stateListeners = new Set();

function notify() {
  for (const fn of stateListeners) {
    try { fn(openState); } catch (e) { console.error('[floatController] listener error', e); }
  }
}

export function pipSupported() {
  return typeof window !== 'undefined' && 'documentPictureInPicture' in window;
}

export function isFloatOpen() {
  return openState;
}

/** 订阅画中画开/关状态（顶栏按钮图标用）。返回取消函数。 */
export function onFloatStateChange(fn) {
  stateListeners.add(fn);
  return () => stateListeners.delete(fn);
}

/** 把主页面样式复制进画中画窗口（CSS Token / 图标字体随之可用） */
function copyStyles(win) {
  [...document.styleSheets].forEach((sheet) => {
    try {
      const css = [...sheet.cssRules].map((r) => r.cssText).join('\n');
      const style = win.document.createElement('style');
      style.textContent = css;
      win.document.head.appendChild(style);
    } catch {
      // 跨域样式表读不了 cssRules，退化为 <link> 引用
      if (sheet.href) {
        const link = win.document.createElement('link');
        link.rel = 'stylesheet';
        link.href = sheet.href;
        win.document.head.appendChild(link);
      }
    }
  });
  // 跟随主页面主题（theme.js 写在 documentElement 上的 data-theme）
  const theme = document.documentElement.getAttribute('data-theme');
  if (theme) win.document.documentElement.setAttribute('data-theme', theme);
  const slim = win.document.createElement('style');
  slim.textContent = 'html,body{margin:0;padding:0}';
  win.document.head.appendChild(slim);
}

// ---- 任务完成系统通知（bug单#22 顺带收益，随浮窗开启绑定） --------------------

/** 请求通知权限（需在用户手势里调用） */
export function requestNotifyPermission() {
  try {
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission();
    }
  } catch { /* 不支持则忽略 */ }
}

let notifierBound = false;

/** 订阅本地任务中心：running → 结束态时发系统通知（模块级只绑一次） */
export function bindNotifier() {
  if (notifierBound || !('Notification' in window)) return;
  notifierBound = true;
  let prev = null;  // 上一帧任务状态（绑定时不通知已在运行的任务）
  const fire = (t) => {
    if (Notification.permission !== 'granted') return;
    const label = t.label || (t.kind === 'xmind' ? '批量生成 XMind' : 'AI 任务');
    const ok = t.status === 'done' || t.status === 'partial';
    const verb = { done: '完成', partial: '完成（部分模块失败）', failed: '失败', interrupted: '已中断', cancelled: '已取消' }[t.status] || '结束';
    const title = ok ? `✅ ${label}${verb}` : `${t.status === 'failed' ? '⚠️' : 'ℹ️'} ${label}${verb}`;
    const body = (t.message || t.question || '').slice(0, 100);
    try { new Notification(title, { body, tag: t.id }); } catch { /* 忽略 */ }
  };
  subscribeTasks((tasks) => {
    if (prev) {
      for (const t of tasks) {
        const was = prev.get(t.id);
        if (was === 'running' && t.status !== 'running') fire(t);
      }
    }
    prev = new Map(tasks.map((t) => [t.id, t.status]));
  });
}

// ---- 画中画窗口管理 ----------------------------------------------------------

/**
 * 打开画中画浮窗（完整任务列表）。已存在时聚焦即可。
 * 优先使用用户上次调整的尺寸（bug单#25），无记录时用默认 380×520。
 * 返回 true=已打开，false=环境不支持；手势被浏览器拒绝时抛错（按钮处提示）。
 */
export async function openFloat() {
  if (pipWin) {
    try { pipWin.focus(); } catch { /* 已关闭 */ }
    return true;
  }
  if (!pipSupported()) return false;
  const win = await window.documentPictureInPicture.requestWindow(loadSavedSize() || PIP_FULL_SIZE);
  copyStyles(win);
  bindSizePersistence(win);
  bindNotifier();
  pipWin = win;
  pipRoot = createRoot(win.document.body);
  openState = true;
  pipRoot.render(createElement(FloatTaskList));
  win.addEventListener('pagehide', () => {
    try { pipRoot?.unmount(); } catch { /* 已卸载 */ }
    pipRoot = null;
    pipWin = null;
    openState = false;
    notify();
  });
  notify();
  return true;
}

export function closeFloat() {
  try { pipRoot?.unmount(); } catch { /* 已卸载 */ }
  try { pipWin?.close(); } catch { /* 已关闭 */ }
  pipRoot = null;
  pipWin = null;
  if (openState) {
    openState = false;
    notify();
  }
}
