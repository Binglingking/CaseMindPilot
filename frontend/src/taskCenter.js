// 任务中心（bug单#19）：跨页面共享的任务进度注册表。
//
// 生成类任务（AI 对话批量生成）由浏览器 SSE 驱动，进度事件在 Chat 页产生；
// 这里提供模块级 pub/sub，让 GlobalProgress 浮窗在任何页面都能订阅渲染，
// 用户无需切回 AI 对话页查看任务是否完成。
//
// 仅跟踪「本标签页发起且连接仍存活」的任务；页面刷新后连接断开，
// 由 GlobalProgress 挂载时对比 /api/batch/list 的 running 批次识别为「已中断」。

let tasks = []; // [{ id, type:'batch', kind, project, batchId, batchName, question, total, done, failed, currentUnit, status, startedAt, endedAt }]
const listeners = new Set();

// 结束态（bug单#26）：记录 endedAt 供「一键清理」按水位线过滤
const ENDED_STATUSES = new Set(['done', 'partial', 'failed', 'interrupted', 'cancelled']);

function emit() {
  const snapshot = [...tasks];
  listeners.forEach((fn) => {
    try { fn(snapshot); } catch (e) { console.error('[taskCenter] listener error', e); }
  });
}

export function subscribeTasks(fn) {
  listeners.add(fn);
  fn([...tasks]);
  return () => listeners.delete(fn);
}

export function getTasks() {
  return [...tasks];
}

/** 注册/更新一个批次生成任务（status: running|done|partial|failed|interrupted） */
export function upsertBatchTask(patch) {
  const id = patch.id;
  if (!id) return;
  const idx = tasks.findIndex((t) => t.id === id);
  const merged = {
    ...(idx >= 0 ? tasks[idx] : {
      type: 'batch', kind: 'testcase', status: 'running',
      total: 0, done: 0, failed: 0, startedAt: Date.now(),
    }),
    ...patch,
  };
  if (ENDED_STATUSES.has(merged.status) && !merged.endedAt) merged.endedAt = Date.now();
  if (idx >= 0) tasks[idx] = merged;
  else tasks.unshift(merged);
  emit();
}

export function setBatchProgress(id, { done, failed, currentUnit, status } = {}) {
  upsertBatchTask({
    id,
    ...(done !== undefined ? { done } : {}),
    ...(failed !== undefined ? { failed } : {}),
    ...(currentUnit !== undefined ? { currentUnit } : {}),
    ...(status !== undefined ? { status } : {}),
  });
}

/** 通用 AI 任务登记（bug单#22）：单次生成/需求分析/评审/需求大纲/@引用补充等
 *  非批次任务。id 需与后端登记一致（前端生成并随请求传 task_id），这样
 *  浮窗本地推送与 GET /api/tasks 服务端轮询可按 id 合并去重。
 *  字段：{ id, type:'ai', kind, label, project, question, total, done, failed,
 *         current, progress, message, status } */
export function upsertTask(patch) {
  upsertBatchTask({ type: 'ai', ...patch });
}

/** 任意字段增量更新（progress/message/current/…）。
 *  仅更新已存在的任务——刷新页面后本地任务已清空，迟到的结束回调不得重建僵尸卡片。 */
export function updateTask(id, patch = {}) {
  if (!id || !tasks.some(t => t.id === id)) return;
  upsertTask({ id, ...patch });
}

/** 通用任务进度便捷方法 */
export function setTaskProgress(id, { done, failed, current, progress, message, status } = {}) {
  updateTask(id, {
    ...(done !== undefined ? { done } : {}),
    ...(failed !== undefined ? { failed } : {}),
    ...(current !== undefined ? { current } : {}),
    ...(progress !== undefined ? { progress } : {}),
    ...(message !== undefined ? { message } : {}),
    ...(status !== undefined ? { status } : {}),
  });
}

/** 任务结束。done 卡片保留直至用户关闭（需求：不用切回来看是否完成）。 */
export function finishTask(id, status) {
  upsertBatchTask({ id, status, currentUnit: null });
}

export function dismissTask(id) {
  tasks = tasks.filter((t) => t.id !== id);
  emit();
}

export function clearProjectTasks(project) {
  tasks = tasks.filter((t) => t.project !== project);
  emit();
}
