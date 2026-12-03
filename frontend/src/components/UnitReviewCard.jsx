import { useState } from 'react';

const SEVERITY_META = {
  high: { label: '高', color: 'var(--c-bad-strong)' },
  medium: { label: '中', color: 'var(--c-warn)' },
  low: { label: '低', color: 'var(--c-info)' },
};

const TYPE_LABEL = {
  coverage: '覆盖缺失',
  granularity: '粒度不当',
  overlap: '模块重叠',
  dependency: '依赖顺序',
  naming: '命名',
  other: '其他',
};

function formatReviewText(review, userNotes) {
  const lines = [];
  if (review?.summary) lines.push(`【AI 总体评价】${review.summary}`);
  const issues = review?.issues || [];
  if (issues.length) {
    lines.push('【AI 评审意见】');
    for (const it of issues) {
      const sev = SEVERITY_META[it.severity]?.label || it.severity || '中';
      const unit = it.unit_id ? `模块「${it.unit_id}」` : '整体';
      const type = TYPE_LABEL[it.type] || it.type || '其他';
      lines.push(`- [${sev}] ${unit}（${type}）：${it.comment || ''}`);
      if (it.suggestion) lines.push(`  建议：${it.suggestion}`);
    }
  }
  if ((userNotes || '').trim()) {
    lines.push('【用户补充意见】');
    lines.push(userNotes.trim());
  }
  return lines.join('\n');
}

/**
 * 模块评审卡（bug单#9.1/9.2）—— AI 分模块后，展示评审意见，用户确认后重新优化模块。
 * props:
 *  - review: {summary, overall_ok, issues:[{unit_id,severity,type,comment,suggestion}]}
 *  - disabled, onConfirm(reviewText), onSkip(), onCancel()
 */
export default function UnitReviewCard({ review, disabled, onConfirm, onSkip, onCancel }) {
  const [notes, setNotes] = useState('');
  const issues = review?.issues || [];
  const noIssues = !issues.length;

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <span className="mi" style={{ fontSize: 18, color: 'var(--c-warn)' }}>rate_review</span>
        <b>模块评审意见</b>
        {review?.overall_ok && !noIssues && (
          <span style={{ fontSize: 12, color: 'var(--c-ok)' }}>整体可行，可选择性吸收</span>
        )}
        {noIssues && (
          <span style={{ fontSize: 12, color: 'var(--c-ok)' }}>AI 评审未发现问题，可直接生成</span>
        )}
      </div>

      {review?.summary && (
        <div style={{ fontSize: 13, opacity: 0.85, marginBottom: 8, lineHeight: 1.6 }}>
          {review.summary}
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 10 }}>
        {issues.map((it, i) => {
          const meta = SEVERITY_META[it.severity] || SEVERITY_META.medium;
          return (
            <div
              key={i}
              style={{
                borderLeft: `3px solid ${meta.color}`, padding: '6px 10px',
                background: 'rgba(var(--c-shadow-rgb),0.2)', borderRadius: 6, fontSize: 13,
              }}
            >
              <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 4 }}>
                <span style={{ color: meta.color, fontWeight: 700, fontSize: 12 }}>
                  [{meta.label}]
                </span>
                {it.unit_id && (
                  <span style={{ opacity: 0.8, fontSize: 12 }}>{it.unit_id}</span>
                )}
                <span style={{ opacity: 0.55, fontSize: 12 }}>
                  {TYPE_LABEL[it.type] || it.type || '其他'}
                </span>
              </div>
              <div style={{ lineHeight: 1.6 }}>{it.comment}</div>
              {it.suggestion && (
                <div style={{ opacity: 0.75, marginTop: 4, fontSize: 12 }}>建议：{it.suggestion}</div>
              )}
            </div>
          );
        })}
      </div>

      <div style={{ fontSize: 12, opacity: 0.6, marginBottom: 4 }}>
        补充你的意见（可留空，将与 AI 评审意见一起用于重新优化模块）：
      </div>
      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        disabled={disabled}
        placeholder="例如：模块A要覆盖移动端；模块B和C合并…"
        style={{
          width: '100%', minHeight: 64, resize: 'vertical',
          background: 'rgba(var(--c-shadow-rgb),0.25)', color: 'inherit',
          border: '1px solid rgba(var(--c-hover-rgb),0.14)', borderRadius: 8,
          padding: 8, fontSize: 13, lineHeight: 1.6, fontFamily: 'inherit',
        }}
      />

      <div style={{ display: 'flex', gap: 8, marginTop: 10, justifyContent: 'flex-end' }}>
        <button className="ghost" disabled={disabled} onClick={onCancel}>取消</button>
        <button className="ghost" disabled={disabled} onClick={onSkip}>
          跳过优化，直接生成
        </button>
        <button
          className="primary"
          disabled={disabled}
          onClick={() => onConfirm(formatReviewText(review, notes))}
        >
          确认，重新优化模块
        </button>
      </div>
    </div>
  );
}
