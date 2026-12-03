// AI 任务卡（bug单#22）：应用内浮窗（GlobalProgress）与画中画浮窗（TaskFloat）
// 共用的统一任务卡片渲染。数据形状见 useTaskFeed.js 的 normalize*。
export const CARD_STYLE = {
  background: 'rgba(var(--c-card-rgb), 0.98)',
  backdropFilter: 'blur(12px)',
  border: '1px solid rgba(var(--c-primary-rgb), 0.3)',
  borderRadius: 12,
  padding: 16,
  boxShadow: '0 8px 32px rgba(var(--c-shadow-rgb), 0.5)',
  animation: 'slideInRight 0.3s ease-out',
};

export const TASK_STATUS = {
  running: { label: '生成中', color: 'var(--c-ok)', icon: 'autorenew' },
  paused: { label: '已暂停', color: 'var(--c-warn)', icon: 'pause_circle' },
  done: { label: '已完成', color: 'var(--c-ok)', icon: 'task_alt' },
  partial: { label: '部分完成', color: 'var(--c-warn)', icon: 'task_alt' },
  failed: { label: '失败', color: 'var(--c-bad-strong)', icon: 'error' },
  interrupted: { label: '已中断', color: 'var(--c-warn)', icon: 'link_off' },
  cancelled: { label: '已取消', color: 'var(--c-text-4)', icon: 'cancel' },
};

// 任务类型 → 图标
export const KIND_ICONS = {
  batch: 'layers', testcase: 'fact_check', xmind: 'account_tree',
  qa: 'help', chat: 'chat', req_analysis: 'assignment',
  augment: 'add_notes', case_review: 'rate_review',
  case_review_apply: 'auto_fix_high', req_outline: 'account_tree',
  split: 'view_module', review_units: 'rate_review', optimize_units: 'tune',
  legacy_analysis: 'analytics', memory_build: 'build',
  atp_pipeline: 'rocket_launch',
};

export function ProgressBar({ percent, color }) {
  return (
    <div style={{
      background: 'var(--c-border)', borderRadius: 4, height: 6,
      overflow: 'hidden', marginBottom: 10,
    }}>
      <div style={{
        width: `${percent}%`, height: '100%',
        background: color || 'linear-gradient(90deg, var(--c-ok), var(--c-primary))',
        transition: 'width 0.3s ease',
      }} />
    </div>
  );
}

export function CardHeader({ icon, iconColor, title, statusLabel, statusColor, spinning, onDismiss, dismissible, actions }) {
  return (
    <div style={{
      display: 'flex', alignItems: 'center',
      justifyContent: 'space-between', marginBottom: 10,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
        <span className="mi" style={{
          color: iconColor, fontSize: 20,
          animation: spinning ? 'pulse 1.4s infinite' : 'none',
        }}>
          {icon}
        </span>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 600, fontSize: 14, color: 'var(--c-text)' }}>
            {title}
          </div>
          {statusLabel && (
            <div style={{ fontSize: 11, color: 'var(--c-text-4)' }}>
              <span style={{ color: statusColor }}>● {statusLabel}</span>
            </div>
          )}
        </div>
      </div>
      <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
        {actions}
        {dismissible && (
          <button
            className="ghost"
            onClick={onDismiss}
            style={{ padding: '4px 8px', fontSize: 11 }}
            title="关闭"
          >
            <span className="mi" style={{ fontSize: 14 }}>close</span>
          </button>
        )}
      </div>
    </div>
  );
}

/** 通用 AI 任务卡：批量 / 单次 / 评审 / 前置步骤 / 中断批次统一渲染 */
export function AiTaskCard({ task, onDismiss, onOpen }) {
  const st = TASK_STATUS[task.status] || TASK_STATUS.running;
  const running = task.status === 'running';
  const total = task.total ?? 0;
  const finished = (task.done || 0) + (task.failed || 0);
  // 有单元计数的用计数算百分比，否则用服务端上报的 progress
  const pct = total > 0 ? Math.round((finished / total) * 100) : (task.progress ?? 0);
  const kindLabel = task.kind === 'xmind' ? 'XMind 思维导图' : '测试用例';
  const title = task.label || `批量生成 · ${kindLabel}`;
  const showUnitCount = total > 0;

  return (
    <div style={CARD_STYLE}>
      <CardHeader
        icon={KIND_ICONS[task.kind] || st.icon}
        iconColor={st.color}
        spinning={running}
        title={title}
        statusLabel={st.label}
        statusColor={st.color}
        dismissible={!running}
        onDismiss={onDismiss}
        actions={onOpen && (
          <button
            className="ghost"
            onClick={onOpen}
            style={{ padding: '4px 8px', fontSize: 11 }}
            title="查看任务详情"
          >
            <span className="mi" style={{ fontSize: 14 }}>open_in_new</span>
            查看
          </button>
        )}
      />
      {(task.question || task.message) && (
        <div style={{
          fontSize: 12, color: 'var(--c-text-2)', marginBottom: 10,
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }} title={task.question || task.message}>
          {task.question || task.message}
        </div>
      )}
      <ProgressBar percent={pct} />
      <div style={{ fontSize: 11, color: 'var(--c-text-2)' }}>
        {showUnitCount ? `${finished}/${total} 模块` : ''}
        {task.failed > 0 ? ` · ${task.failed} 失败` : ''}
        {showUnitCount ? ` · ${pct}%` : ''}
        {running && task.current ? ` · 正在生成：${task.current}` : ''}
        {task.message && running ? (showUnitCount || task.current ? ' · ' : '') + task.message : ''}
        {task.status === 'interrupted' ? ' · 页面刷新或连接断开，可在 AI 对话中继续生成' : ''}
      </div>
    </div>
  );
}
