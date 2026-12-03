// 统一任务流（bug单#22）：本地 taskCenter 即时推送 + GET /api/tasks 轮询合并。
//
// - 本地推送：本标签页发起的任务（批量 SSE / 单次生成 / 评审 / 前置步骤），
//   事件到达即渲染，零延迟；
// - 服务端轮询：/api/tasks 聚合注册器 + 批次 manifest + 五阶段/记忆构建，
//   让刷新页面、第二个标签页、画中画浮窗都能看到同样的任务；
// - 合并规则：服务端任务为底，本地同 id 任务覆盖（SSE 事件更即时）；
//   已手动关闭/已一键清理的任务不再因轮询或重开浮窗重新出现（bug单#26）。
import { useState, useEffect } from 'react';
import { api } from './api';
import { subscribeTasks, getTasks } from './taskCenter.js';

const POLL_MS = 2000;

const STATUS_ORDER = {
  running: 0, paused: 1, interrupted: 2, failed: 2, partial: 3, done: 4,
};

const ENDED = new Set(['done', 'partial', 'failed', 'interrupted', 'cancelled']);

// ---- 跨实例共享的隐藏状态（bug单#26）------------------------------------
// 关闭单条/一键清理必须跨浮窗实例（应用内面板、画中画、第二标签页）生效，
// 且要扛住 /api/tasks 对完成态任务 600s 的回显，因此持久化到 localStorage，
// 并以 storage 事件跨窗口同步。
const DISMISS_KEY = 'casemind.dismissedTasks';      // { [taskId]: dismissedAtMs }
const HIDE_BEFORE_KEY = 'casemind.tasksHideBefore'; // 一键清理水位线（ms）
const DISMISS_TTL = 24 * 60 * 60 * 1000;            // 关闭记录超一天自动作废

function loadJson(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key) || 'null');
    return v ?? fallback;
  } catch { return fallback; }
}

function pruneDismissed(map) {
  const cutoff = Date.now() - DISMISS_TTL;
  const next = {};
  for (const [id, ts] of Object.entries(map)) {
    if (ts >= cutoff) next[id] = ts;
  }
  return next;
}

let dismissedMap = pruneDismissed(loadJson(DISMISS_KEY, {}));
let hideBefore = Number(loadJson(HIDE_BEFORE_KEY, 0)) || 0;
const hideListeners = new Set();

function persistHide() {
  try {
    localStorage.setItem(DISMISS_KEY, JSON.stringify(dismissedMap));
    localStorage.setItem(HIDE_BEFORE_KEY, JSON.stringify(hideBefore));
  } catch { /* 存储不可用时仅本页实例生效 */ }
}

function notifyHideListeners() {
  hideListeners.forEach((fn) => {
    try { fn(); } catch (e) { console.error('[useTaskFeed] hide listener error', e); }
  });
}

if (typeof window !== 'undefined') {
  // 其他窗口（画中画浮窗 / 第二标签页）改动了隐藏状态 → 本页同步
  window.addEventListener('storage', (e) => {
    if (e.key === DISMISS_KEY || e.key === HIDE_BEFORE_KEY) {
      dismissedMap = pruneDismissed(loadJson(DISMISS_KEY, {}));
      hideBefore = Number(loadJson(HIDE_BEFORE_KEY, 0)) || 0;
      notifyHideListeners();
    }
  });
}

/** 关闭单条任务：持久化，重开浮窗/换标签页都不再出现（bug单#26） */
export function dismissTaskEverywhere(id) {
  if (!id) return;
  dismissedMap = { ...dismissedMap, [id]: Date.now() };
  persistHide();
  notifyHideListeners();
}

/** 一键清理：隐藏当前所有已结束任务（进行中/暂停不受影响）。
 *  只影响此刻之前结束的任务，之后新结束的任务仍正常显示。 */
export function hideAllFinishedTasks() {
  hideBefore = Date.now();
  persistHide();
  notifyHideListeners();
}

// 任务重新运行（如「继续生成」复用同一批次 id）→ 解除其关闭记录，新结果仍可见
function reviveRunning(serverTasks, localTasks) {
  const runningIds = [
    ...serverTasks.filter((t) => t.status === 'running').map((t) => t.task_id),
    ...localTasks.filter((t) => t.status === 'running').map((t) => t.id),
  ];
  if (!runningIds.some((id) => dismissedMap[id])) return;
  dismissedMap = { ...dismissedMap };
  for (const id of runningIds) delete dismissedMap[id];
  persistHide();
  notifyHideListeners();
}

function normalizeServer(t) {
  return {
    id: t.task_id,
    project: t.project,
    kind: t.kind,
    label: t.label || null,
    question: t.question || '',
    status: t.status,
    message: t.message || '',
    total: t.total ?? null,
    done: t.done ?? 0,
    failed: t.failed ?? 0,
    current: t.current || null,
    progress: t.progress ?? null,
    startedAt: t.started_at ? t.started_at * 1000 : 0,
    endedAt: t.ended_at ? t.ended_at * 1000 : 0,
    source: 'server',
  };
}

function normalizeLocal(t) {
  return {
    id: t.id,
    project: t.project,
    kind: t.kind,
    label: t.label || null,
    question: t.question || t.batchName || '',
    status: t.status,
    message: t.message || '',
    total: t.total ?? 0,
    done: t.done ?? 0,
    failed: t.failed ?? 0,
    current: t.current || t.currentUnit || null,
    progress: t.progress ?? null,
    startedAt: t.startedAt || 0,
    endedAt: t.endedAt || 0,
    source: 'local',
  };
}

function mergeTasks(serverTasks, localTasks) {
  const byId = new Map();
  for (const t of serverTasks) {
    const n = normalizeServer(t);
    if (n.id) byId.set(n.id, n);
  }
  for (const t of localTasks) {
    const n = normalizeLocal(t);
    const ex = byId.get(n.id);
    // 本地（SSE/即时回调）比 2s 轮询快，同 id 时以本地为准
    byId.set(n.id, ex ? { ...ex, ...n } : n);
  }
  return [...byId.values()].sort((a, b) =>
    (STATUS_ORDER[a.status] ?? 5) - (STATUS_ORDER[b.status] ?? 5)
    || (b.startedAt || 0) - (a.startedAt || 0));
}

const endedTs = (t) => t.endedAt || t.startedAt || 0;

/**
 * @param {string|null} project  null = 全部项目（画中画浮窗用）
 * @returns {{ tasks: Array, dismiss: (id: string) => void, clearHistory: () => void }}
 */
export function useTaskFeed(project = null) {
  const [serverTasks, setServerTasks] = useState([]);
  const [localTasks, setLocalTasks] = useState(getTasks());
  const [, setHideVersion] = useState(0); // 共享隐藏状态变更 → 重渲染

  useEffect(() => subscribeTasks(setLocalTasks), []);

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const r = await api.tasks(project || null);
        if (alive) {
          setServerTasks(r.tasks || []);
          reviveRunning(r.tasks || [], getTasks());
        }
      } catch { /* 轮询失败静默，下轮重试 */ }
    };
    poll();
    const timer = setInterval(poll, POLL_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [project]);

  // 订阅共享隐藏状态（本页 dismiss/清理 + 其他窗口 storage 事件）
  useEffect(() => {
    const bump = () => setHideVersion((v) => v + 1);
    hideListeners.add(bump);
    return () => hideListeners.delete(bump);
  }, []);

  const dismiss = dismissTaskEverywhere;
  const clearHistory = hideAllFinishedTasks;

  const tasks = mergeTasks(serverTasks, localTasks)
    .filter((t) => {
      if (!ENDED.has(t.status)) return true;       // 运行中/暂停始终可见
      if (endedTs(t) < hideBefore) return false;   // 一键清理水位线（bug单#26）
      if (dismissedMap[t.id]) return false;        // 手动关闭过（bug单#26）
      return true;
    });
  return { tasks, dismiss, clearHistory };
}
