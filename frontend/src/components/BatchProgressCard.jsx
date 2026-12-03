import React from 'react';

function StatusIcon({ status }) {
  if (status === 'done' || status === 'completed') return <span className="mi" style={{ color: '#7fd17f', fontSize: 16, verticalAlign: -3 }}>check_circle</span>;
  if (status === 'failed') return <span className="mi" style={{ color: 'var(--c-bad-strong)', fontSize: 16, verticalAlign: -3 }}>error</span>;
  if (status === 'running') return <span className="mi" style={{ color: 'var(--c-primary)', fontSize: 16, verticalAlign: -3 }}>hourglass_top</span>;
  return <span className="mi" style={{ color: 'var(--c-text-4)', fontSize: 16, verticalAlign: -3 }}>schedule</span>;
}

function statusLabel(s) {
  return { pending: '等待', running: '生成中', done: '完成', completed: '完成', failed: '失败' }[s] || s;
}

/**
 * Live progress card during batch run.
 * Props:
 *   batchName, kind
 *   units = [{ unit_id, name, status, case_count?, node_count?, duration_ms?, error? }]
 *   currentUnitId?
 *   batchStatus  — 'running' | 'done' | 'partial' | 'failed'
 */
export default function BatchProgressCard({ batchName, kind, units = [], currentUnitId, batchStatus = 'running' }) {
  const total = units.length;
  const done = units.filter(u => u.status === 'done' || u.status === 'completed').length;
  const failed = units.filter(u => u.status === 'failed').length;
  const pct = total > 0 ? Math.round(((done + failed) / total) * 100) : 0;
  const kindLabel = kind === 'xmind' ? '思维导图' : '测试用例';
  const finished = batchStatus !== 'running';

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
          <span className="mi" style={{ color: 'var(--c-primary)' }}>
            {finished ? 'task_alt' : 'autorenew'}
          </span>
          {finished ? '生成完成' : '批量生成中'} · {kindLabel}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          {done}/{total} 完成{failed > 0 ? ` · ${failed} 失败` : ''} · {pct}%
        </div>
      </div>
      <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
        批次名：{batchName}
      </div>

      <div style={{
        height: 6, background: 'rgba(var(--c-hover-rgb),0.08)', borderRadius: 3,
        overflow: 'hidden', marginBottom: 10,
      }}>
        <div style={{
          height: '100%',
          width: `${pct}%`,
          background: failed > 0 ? '#e7b25b' : '#7fb1ff',
          transition: 'width .25s ease',
        }} />
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 240, overflowY: 'auto' }}>
        {units.map((u, i) => {
          const isCurrent = u.unit_id === currentUnitId && (u.status === 'running' || u.status === 'pending');
          return (
            <div key={u.unit_id || i} className="row" style={{
              gap: 8, padding: '6px 10px', borderRadius: 6,
              background: isCurrent ? 'rgba(var(--c-primary-rgb),0.12)' : 'rgba(var(--c-input-rgb),0.4)',
              border: '1px solid rgba(var(--c-hover-rgb),0.06)',
              alignItems: 'center',
            }}>
              <StatusIcon status={u.status} />
              <span style={{ flex: 1, fontSize: 13 }}>{u.name || u.unit_id}</span>
              <span className="muted" style={{ fontSize: 11 }}>
                {(u.status === 'done' || u.status === 'completed') && (kind === 'testcase' ? `${u.case_count || 0} 条` : `${u.node_count || 0} 节点`)}
                {u.status === 'failed' && (u.error ? `错误：${u.error.slice(0, 40)}` : '失败')}
                {u.status === 'running' && '生成中…'}
                {u.status === 'pending' && statusLabel(u.status)}
                {u.duration_ms ? ` · ${(u.duration_ms / 1000).toFixed(1)}s` : ''}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
