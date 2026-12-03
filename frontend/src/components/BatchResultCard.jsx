import React from 'react';

function StatusBadge({ status }) {
  // rgb 三元组用于 rgba(var(--x),a)，避免对 var() 做 hex 追加（无效 CSS）
  const map = {
    done: { c: 'var(--c-ok)', rgb: 'var(--c-ok-rgb)', t: '完成' },
    completed: { c: 'var(--c-ok)', rgb: 'var(--c-ok-rgb)', t: '完成' },
    failed: { c: 'var(--c-bad-strong)', rgb: 'var(--c-bad-strong-rgb)', t: '失败' },
    running: { c: 'var(--c-primary)', rgb: 'var(--c-primary-rgb)', t: '运行中' },
    pending: { c: 'var(--c-text-3)', rgb: 'var(--c-hover-rgb)', t: '等待' },
  };
  const s = map[status] || map.pending;
  return (
    <span style={{
      display: 'inline-block', padding: '1px 8px', borderRadius: 8, fontSize: 11,
      color: s.c, border: `1px solid rgba(${s.rgb},0.45)`, background: `rgba(${s.rgb},0.12)`,
    }}>{s.t}</span>
  );
}

/**
 * Finalized batch summary card.
 * Props:
 *   manifest  — { batch_id, batch_name, kind, status, units: [...] }
 *   onDownload(fmt)   fmt = 'merged' | 'zip'
 *   onPreviewUnit(unit)
 *   onRetry?()        重试失败/未完成模块（bug单#19：继续生成）
 *   interrupted?      生成曾被中断（页面刷新/连接断开），顶部显示提示条
 */
export default function BatchResultCard({ manifest, onDownload, onPreviewUnit, onRetry, interrupted }) {
  if (!manifest) return null;
  const units = manifest.units || [];
  const kind = manifest.kind;
  const kindLabel = kind === 'xmind' ? '思维导图' : '测试用例';
  const total = units.length;
  const done = units.filter(u => u.status === 'done' || u.status === 'completed').length;
  const failed = units.filter(u => u.status === 'failed').length;
  const unfinished = units.filter(u => u.status === 'running' || u.status === 'pending').length;
  const canRetry = failed > 0 || unfinished > 0;
  const retryLabel = failed > 0 && unfinished === 0 ? '重试失败模块' : '继续生成未完成模块';
  const totalCount = units.reduce(
    (s, u) => s + (kind === 'testcase' ? (u.case_count || 0) : (u.node_count || 0)),
    0,
  );
  const totalMs = units.reduce((s, u) => s + (u.duration_ms || 0), 0);

  const mergedLabel = kind === 'testcase' ? '下载合并 Excel' : '下载合并 MD';
  const mergedFilename = kind === 'testcase'
    ? `${manifest.batch_name}.xlsx`
    : `${manifest.batch_name}.md`;

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      {interrupted && (
        <div className="row" style={{
          gap: 8, alignItems: 'center', marginBottom: 10, padding: '8px 12px',
          borderRadius: 8, fontSize: 12,
          background: 'rgba(var(--c-warn-rgb),0.12)', border: '1px solid rgba(var(--c-warn-rgb),0.35)',
          color: 'var(--c-text)',
        }}>
          <span className="mi" style={{ fontSize: 16, color: 'var(--c-warn)' }}>warning</span>
          生成已中断（页面刷新或连接断开）。已完成的模块不受影响，可点击「继续生成未完成模块」补齐。
        </div>
      )}
      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
            <span className="mi" style={{ color: 'var(--c-ok)' }}>folder_zip</span>
            {manifest.batch_name}
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
            {kindLabel} · {done}/{total} 完成{failed > 0 ? ` · ${failed} 失败` : ''} ·
            {' '}共 {totalCount} {kind === 'testcase' ? '条用例' : '节点'} ·
            {' '}{(totalMs / 1000).toFixed(1)}s
          </div>
        </div>
        <StatusBadge status={manifest.status} />
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginBottom: 10, maxHeight: 220, overflowY: 'auto' }}>
        {units.map((u, i) => (
          <div key={u.unit_id || i} className="row" style={{
            gap: 8, padding: '6px 10px', borderRadius: 6,
            background: 'rgba(var(--c-input-rgb),0.5)',
            border: '1px solid rgba(var(--c-hover-rgb),0.06)',
            alignItems: 'center',
          }}>
            <span style={{ width: 22, textAlign: 'right', fontSize: 11, color: 'var(--c-text-4)' }}>{i + 1}.</span>
            <span style={{ flex: 1, fontSize: 13 }}>{u.name || u.unit_id}</span>
            <span className="muted" style={{ fontSize: 11 }}>
              {(u.status === 'done' || u.status === 'completed') && (kind === 'testcase' ? `${u.case_count || 0} 条` : `${u.node_count || 0} 节点`)}
              {u.status === 'failed' && (u.error ? `错误：${String(u.error).slice(0, 32)}` : '失败')}
            </span>
            <StatusBadge status={u.status} />
            <button
              className="ghost"
              style={{ padding: '2px 8px', fontSize: 11 }}
              disabled={u.status !== 'done' && u.status !== 'completed'}
              onClick={() => onPreviewUnit?.(u)}
            >
              查看
            </button>
          </div>
        ))}
      </div>

      <div className="row" style={{ justifyContent: 'flex-end', gap: 6 }}>
        {onRetry && canRetry && (
          <button className="ghost" onClick={onRetry} style={{ padding: '4px 12px', fontSize: 12 }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>refresh</span>
            {retryLabel}
          </button>
        )}
        {kind === 'xmind' && (
          <button
            className="primary"
            onClick={() => onDownload?.('xmind')}
            style={{ padding: '4px 14px', fontSize: 12 }}
            disabled={done === 0}
          >
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>account_tree</span>
            下载 XMind
          </button>
        )}
        <button
          className="ghost"
          onClick={() => onDownload?.('zip')}
          style={{ padding: '4px 12px', fontSize: 12 }}
          disabled={done === 0}
        >
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>archive</span>
          下载整个文件夹（zip）
        </button>
        <button
          className="primary"
          onClick={() => onDownload?.('merged', mergedFilename)}
          style={{ padding: '4px 14px', fontSize: 12 }}
          disabled={done === 0}
        >
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>download</span>
          {mergedLabel}
        </button>
      </div>
    </div>
  );
}
