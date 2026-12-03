// 缩略任务徽标（bug单#22 验收）：浮窗的缩略版，圆形、按状态变色、
// 只显示关键信息（状态图标 + 进度% / 模块计数，多任务时角标显示数量）。
// 应用内（GlobalProgress）与 Windows 全局画中画浮窗（FloatContent）共用同款：
// 画中画缩略窗为 240×68（Chrome 桌面端画中画窗口最小 240×52），圆标居中其中，
// 窗口底色与页面一致，视觉上即一颗悬浮的圆形状态灯。
// 颜色：进行中黄色 / 已完成绿色 / 失败红色（用户验收口径）。

const STATUS_COLORS = {
  running: 'var(--c-warn)',       // 进行中：黄
  done: 'var(--c-ok)',            // 已完成：绿
  failed: 'var(--c-bad-strong)',  // 失败：红
};

const STATUS_LABEL = {
  running: '进行中',
  done: '已完成',
  failed: '失败',
};

/** 单任务的进度百分比（有模块计数用计数，否则用服务端 progress） */
export function pctOfTask(t) {
  const total = t.total ?? 0;
  if (total > 0) return Math.round((((t.done || 0) + (t.failed || 0)) / total) * 100);
  return t.progress ?? 0;
}

/**
 * 把任务流（+ 可选的五阶段/记忆构建 tracker）聚合为单状态。
 * 返回 { status, pct, primary, runningCount, failedCount, total }；无任务时 status 为 null。
 * 规则：有运行中 → running；否则有失败/中断 → failed；否则有已结束 → done。
 */
export function aggregateTasks(tasks, tracker = null) {
  const list = tasks || [];
  const running = list.filter(t => t.status === 'running' || t.status === 'paused');
  const failed = list.filter(t => t.status === 'failed' || t.status === 'interrupted');
  const finished = list.filter(t => ['done', 'partial', 'cancelled'].includes(t.status));
  const trackerActive = !!(tracker && tracker.running);

  let status = null;
  let pct = 0;
  let primary = null; // 代表任务（提供标签）
  if (running.length > 0 || trackerActive) {
    status = 'running';
    primary = running[0] || null;
    pct = Math.max(0, ...running.map(pctOfTask));
    if (trackerActive) pct = Math.max(pct, tracker.pct || 0);
  } else if (failed.length > 0) {
    status = 'failed';
    primary = failed[0];
  } else if (finished.length > 0 || (tracker && !trackerActive)) {
    status = 'done';
    pct = 100;
    primary = finished[0] || null;
  }
  return {
    status, pct, primary,
    runningCount: running.length + (trackerActive ? 1 : 0),
    failedCount: failed.length,
    total: list.length + (tracker ? 1 : 0),
  };
}

/**
 * 圆形缩略任务浮标（bug单#22 验收）：应用内与画中画全局浮窗共用同款。
 * @param {Array}   tasks   任务流（useTaskFeed 的 tasks）
 * @param {object|null} tracker 五阶段/记忆构建进度卡信息 { running, pct, label }
 * @param {number}  size    圆标直径（应用内 64；画中画缩略窗 48，居中在 240×68 最小窗里）
 * @param {Function} onExpand 点击主体 → 展开/切换完整版
 * @param {Function} onClose  点击 × → 手动关闭（应用内隐藏至下一任务；画中画关窗）
 */
export default function CompactTaskBadge({
  tasks, tracker = null, onExpand, onClose, size = 64,
}) {
  const agg = aggregateTasks(tasks, tracker);
  if (!agg.status) return null;
  const color = STATUS_COLORS[agg.status];
  const running = agg.status === 'running';
  const icon = running ? 'autorenew' : (agg.status === 'failed' ? 'error' : 'check_circle');

  const title = [
    agg.primary?.label,
    STATUS_LABEL[agg.status],
    running ? `${agg.pct}%` : null,
    agg.failedCount > 0 ? `${agg.failedCount} 个失败` : null,
    agg.total > 1 ? `共 ${agg.total} 个任务` : null,
  ].filter(Boolean).join(' · ');

  return (
    <div style={{ position: 'relative', width: size, height: size }}>
      <button
        onClick={onExpand}
        title={title}
        style={{
          width: size, height: size, borderRadius: '50%', border: 'none',
          cursor: 'pointer', padding: 0,
          background: color, color: 'var(--c-bg)',
          display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
          boxShadow: '0 6px 24px rgba(var(--c-shadow-rgb), 0.45)',
        }}
      >
        <span className="mi" style={{
          fontSize: 22, lineHeight: 1,
          animation: running ? 'pulse 1.4s infinite' : 'none',
        }}>
          {icon}
        </span>
        <span style={{ fontSize: 12, fontWeight: 700, lineHeight: 1.4 }}>
          {running ? `${agg.pct}%` : STATUS_LABEL[agg.status]}
        </span>
      </button>
      {agg.total > 1 && (
        <span style={{
          position: 'absolute', top: -4, left: -4, minWidth: 18, height: 18,
          borderRadius: 999, background: 'var(--c-text)', color: 'var(--c-bg)',
          fontSize: 10, fontWeight: 700, display: 'grid', placeItems: 'center',
          padding: '0 4px', boxSizing: 'border-box',
        }}>
          {agg.total}
        </span>
      )}
      <button
        onClick={(e) => { e.stopPropagation(); onClose?.(); }}
        title="关闭浮窗（下一个任务开始时会重新显示）"
        style={{
          position: 'absolute', top: -7, right: -7, width: 20, height: 20,
          borderRadius: '50%', border: '1px solid var(--c-border)',
          background: 'var(--c-card)', color: 'var(--c-text-2)',
          cursor: 'pointer', display: 'grid', placeItems: 'center', padding: 0, lineHeight: 1,
        }}
      >
        <span className="mi" style={{ fontSize: 13 }}>close</span>
      </button>
    </div>
  );
}
