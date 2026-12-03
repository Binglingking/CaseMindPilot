import { useState } from 'react';
import { useExportNameDialog } from './ExportNameDialog.jsx';
import { api } from '../api.js';

const TYPE_META = {
  optimize: { label: '需优化', color: 'var(--c-warn)', rgb: 'var(--c-warn-rgb)' },
  supplement: { label: '需补充', color: 'var(--c-info)', rgb: 'var(--c-info-rgb)' },
};

/**
 * 用例评审卡（bug单#12 + 验收②改造）—— AI 分批评审后返回**问题总结**（不逐条罗列用例），
 * 用户编辑/勾选问题后确认，AI 仅按勾选的问题生成优化/补充用例，
 * 结果写入**独立补充用例文件**（不与原用例文件合并），并支持直接下载。
 * props:
 *  - project: 当前项目（用于下载）
 *  - data: {summary, problems:[{p_index,type,case_names,description,suggestion,related_cases}], sources, case_count, chunk_count, failed_chunks}
 *  - result: null | {output_file, case_count}  已应用结果（非空时只读）
 *  - disabled: bool
 *  - onConfirm(items): 确认应用（items 为勾选的问题条目）
 */
export default function CaseReviewCard({ project, data, result, disabled, onConfirm }) {
  const [problems, setProblems] = useState(() =>
    (data?.problems || []).map((p) => ({ ...p, include: true })));
  const [requestExportName, exportDialog] = useExportNameDialog();

  const readOnly = !!result || disabled;
  const selected = problems.filter((p) => p.include);

  const patch = (idx, kv) => {
    setProblems((prev) => prev.map((p, i) => (i === idx ? { ...p, ...kv } : p)));
  };

  // bug单#12验收②：补充用例为独立文件，支持直接下载（Excel / 源 JSON）
  function downloadExcel() {
    if (!project || !result?.output_file) return;
    const def = (result.output_file || '补充用例').replace(/\.[^.]+$/, '') + '.xlsx';
    requestExportName(def, (name) => api.exportOutputExcel(project, 'testcase', result.output_file, name));
  }
  function downloadSource() {
    if (!project || !result?.output_file) return;
    requestExportName(result.output_file, (name) => api.downloadOutput(project, 'testcase', result.output_file, name));
  }

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
        <span className="mi" style={{ fontSize: 18, color: 'var(--c-info)' }}>fact_check</span>
        <b>AI 用例评审</b>
        <span style={{ fontSize: 12, opacity: 0.6 }}>
          共评审 {data?.case_count ?? 0} 条{data?.chunk_count > 1 ? ` · ${data.chunk_count} 批` : ''}
          {data?.failed_chunks > 0 ? ` · ${data.failed_chunks} 批失败` : ''}
        </span>
      </div>

      {data?.summary && (
        <div style={{
          fontSize: 13, opacity: 0.85, marginBottom: 8, lineHeight: 1.6,
          padding: '8px 10px', borderRadius: 8,
          background: 'rgba(var(--c-info-rgb),0.08)', border: '1px solid rgba(var(--c-info-rgb),0.18)',
        }}>
          {data.summary}
        </div>
      )}

      {!!result && (
        <div
          style={{
            fontSize: 13, color: 'var(--c-ok)', marginBottom: 10,
            padding: '8px 10px', background: 'rgba(var(--c-ok-rgb),0.1)',
            border: '1px solid rgba(var(--c-ok-rgb),0.3)', borderRadius: 8,
          }}
        >
          <div>✓ 已生成 {result.case_count} 条优化/补充用例（独立文件，不改动原用例）：{result.output_file}</div>
          {project && (
            <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
              <button className="primary" style={{ padding: '4px 12px', fontSize: 12 }} onClick={downloadExcel}>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>grid_on</span>
                下载 Excel
              </button>
              <button className="ghost" style={{ padding: '4px 12px', fontSize: 12 }} onClick={downloadSource}>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>data_object</span>
                下载源文件
              </button>
            </div>
          )}
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 360, overflowY: 'auto' }}>
        {problems.map((p, idx) => {
          const meta = TYPE_META[p.type] || TYPE_META.optimize;
          return (
            <div
              key={p.p_index ?? idx}
              style={{
                border: `1px solid rgba(${meta.rgb},0.2)`, borderRadius: 8,
                padding: '8px 10px', background: 'rgba(var(--c-shadow-rgb),0.2)', fontSize: 13,
                opacity: p.include ? 1 : 0.5,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: readOnly ? 'default' : 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={p.include}
                    disabled={readOnly}
                    onChange={(e) => patch(idx, { include: e.target.checked })}
                  />
                  <span style={{ fontWeight: 600 }}>问题 {p.p_index ?? idx + 1}</span>
                </label>
                <span
                  style={{
                    fontSize: 11, padding: '1px 8px', borderRadius: 999,
                    background: `rgba(${meta.rgb},0.13)`, color: meta.color, border: `1px solid rgba(${meta.rgb},0.35)`,
                  }}
                >
                  {meta.label}
                </span>
                {!!p.case_names?.length && (
                  <span style={{ display: 'flex', gap: 4, flexWrap: 'wrap', minWidth: 0 }}>
                    {p.case_names.map((n, i) => (
                      <span
                        key={i}
                        className="mono"
                        style={{
                          fontSize: 11, padding: '1px 8px', borderRadius: 6,
                          background: 'rgba(var(--c-hover-rgb),0.12)', color: 'var(--c-text-2)',
                          maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                        }}
                        title={n}
                      >
                        {n}
                      </span>
                    ))}
                  </span>
                )}
              </div>

              <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div>
                  <div style={{ fontSize: 11, opacity: 0.55, marginBottom: 2 }}>问题说明（可编辑）</div>
                  <textarea
                    value={p.description || ''}
                    disabled={readOnly}
                    onChange={(e) => patch(idx, { description: e.target.value })}
                    style={{
                      width: '100%', minHeight: 40, resize: 'vertical',
                      background: 'rgba(var(--c-shadow-rgb),0.25)', color: 'inherit',
                      border: '1px solid rgba(var(--c-hover-rgb),0.1)', borderRadius: 6,
                      padding: 6, fontSize: 12, lineHeight: 1.5, fontFamily: 'inherit',
                    }}
                  />
                </div>
                <div>
                  <div style={{ fontSize: 11, opacity: 0.55, marginBottom: 2 }}>优化/补充建议（可编辑）</div>
                  <textarea
                    value={p.suggestion || ''}
                    disabled={readOnly}
                    onChange={(e) => patch(idx, { suggestion: e.target.value })}
                    style={{
                      width: '100%', minHeight: 48, resize: 'vertical',
                      background: 'rgba(var(--c-shadow-rgb),0.25)', color: 'inherit',
                      border: '1px solid rgba(var(--c-hover-rgb),0.1)', borderRadius: 6,
                      padding: 6, fontSize: 12, lineHeight: 1.5, fontFamily: 'inherit',
                    }}
                  />
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {!!data?.sources?.length && (
        <div style={{ fontSize: 12, opacity: 0.55, marginTop: 8 }}>
          评审来源：{data.sources.join('、')}
        </div>
      )}

      {!result && (
        <div style={{ display: 'flex', gap: 8, marginTop: 10, justifyContent: 'flex-end' }}>
          <span style={{ fontSize: 12, opacity: 0.6, alignSelf: 'center', marginRight: 'auto' }}>
            已选 {selected.length} 个问题待处理
          </span>
          <button
            className="primary"
            disabled={readOnly || !selected.length}
            onClick={() => onConfirm(selected.map(({ include, ...rest }) => rest))}
          >
            确认，生成补充用例（{selected.length} 项）
          </button>
        </div>
      )}
      {exportDialog}
    </div>
  );
}
