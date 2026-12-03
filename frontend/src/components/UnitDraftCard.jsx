import React, { useMemo, useState } from 'react';

/**
 * Inline bubble card for confirming the AI split result before starting batch run.
 * Props:
 *   draft   = { question, kind, units, rationale, fallback }
 *   onConfirm(units, opts)  — opts = { max_parallel }
 *   onCancel()
 *   disabled — set true once batch has started, locks the card
 *   reviewMode — 开启模块评审时主按钮变为「下一步：模块评审」（bug单#9.1/9.2）
 *   optimized  — 当前草稿是否已按评审意见重新优化（bug单#9）
 */
export default function UnitDraftCard({ draft, onConfirm, onCancel, disabled = false,
                                        reviewMode = false, optimized = false }) {
  const initialUnits = useMemo(() => (draft?.units || []).map(u => ({
    unit_id: u.unit_id,
    name: u.name || '',
    description: u.description || '',
    estimated_cases: Number(u.estimated_cases || 0),
  })), [draft]);

  const [units, setUnits] = useState(initialUnits);
  const [maxParallel, setMaxParallel] = useState(1);
  const [expandedIdx, setExpandedIdx] = useState(-1);

  const kindLabel = draft?.kind === 'xmind' ? '思维导图' : '测试用例';
  const totalEst = units.reduce((s, u) => s + (Number(u.estimated_cases) || 0), 0);

  function updateUnit(i, patch) {
    setUnits(prev => prev.map((u, idx) => idx === i ? { ...u, ...patch } : u));
  }
  function removeUnit(i) {
    setUnits(prev => prev.filter((_, idx) => idx !== i));
  }
  function moveUnit(i, dir) {
    setUnits(prev => {
      const next = prev.slice();
      const j = i + dir;
      if (j < 0 || j >= next.length) return prev;
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  }
  function addUnit() {
    let idx = units.length + 1;
    let uid = `unit_${idx}`;
    const taken = new Set(units.map(u => u.unit_id));
    while (taken.has(uid)) uid = `unit_${++idx}`;
    setUnits(prev => [...prev, {
      unit_id: uid, name: `新模块 ${prev.length + 1}`, description: '', estimated_cases: 30,
    }]);
  }

  function canConfirm() {
    if (disabled) return false;
    if (units.length === 0) return false;
    const ids = new Set();
    for (const u of units) {
      if (!u.unit_id || !u.name?.trim()) return false;
      if (ids.has(u.unit_id)) return false;
      ids.add(u.unit_id);
    }
    return true;
  }

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
            <span className="mi" style={{ color: 'var(--c-primary)' }}>workspaces</span>
            AI 拆分结果 · {kindLabel} · {units.length} 个模块
          </div>
          {draft?.rationale && (
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              拆分依据：{draft.rationale}
            </div>
          )}
          {draft?.fallback && (
            <div style={{ fontSize: 12, marginTop: 4, color: 'var(--c-warn)' }}>
              ⚠ AI 拆分失败，已使用单模块回退方案，可手动调整后继续。
            </div>
          )}
          {optimized && (
            <div style={{ fontSize: 12, marginTop: 4, color: 'var(--c-ok)', display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="mi" style={{ fontSize: 14 }}>verified</span>
              已按评审意见优化，可继续调整或开始生成
            </div>
          )}
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          预计 {totalEst} 条
        </div>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 10 }}>
        {/* 表头 */}
        <div className="row" style={{ gap: 6, alignItems: 'center', padding: '4px 10px', background: 'rgba(var(--c-primary-rgb),0.08)', borderRadius: 6 }}>
          <span className="muted" style={{ width: 22, textAlign: 'right', fontSize: 12 }}>#</span>
          <span className="muted" style={{ flex: 1, fontSize: 12 }}>模块名称</span>
          <span className="muted" style={{ width: 110, fontSize: 12 }}>标识符</span>
          <span className="muted" style={{ width: 70, fontSize: 12, textAlign: 'center' }}>用例数</span>
          <span style={{ width: 120 }}></span>
        </div>

        {units.map((u, i) => {
          const dup = units.filter(x => x.unit_id === u.unit_id).length > 1;
          const expanded = expandedIdx === i;
          return (
            <div key={i} className="card" style={{
              padding: 10,
              background: 'rgba(var(--c-input-rgb),0.5)',
              border: dup ? '1px solid var(--c-bad-strong)' : '1px solid rgba(var(--c-hover-rgb),0.08)',
            }}>
              <div className="row" style={{ gap: 6, alignItems: 'center' }}>
                <span className="muted" style={{ width: 22, textAlign: 'right', fontSize: 12 }}>{i + 1}.</span>
                <input
                  value={u.name}
                  disabled={disabled}
                  onChange={e => updateUnit(i, { name: e.target.value })}
                  placeholder="模块名称"
                  style={{ flex: 1, background: 'rgba(var(--c-input-rgb),0.5)', color: 'var(--c-text)', border: '1px solid rgba(var(--c-hover-rgb),0.08)' }}
                />
                <input
                  value={u.unit_id}
                  disabled={disabled}
                  onChange={e => updateUnit(i, { unit_id: e.target.value.trim() })}
                  placeholder="ID"
                  style={{ width: 110, fontSize: 12, background: 'rgba(var(--c-input-rgb),0.5)', color: 'var(--c-text)', border: '1px solid rgba(var(--c-hover-rgb),0.08)' }}
                  title={dup ? 'unit_id 重复' : ''}
                />
                <input
                  type="number" min={1} max={200}
                  value={u.estimated_cases}
                  disabled={disabled}
                  onChange={e => updateUnit(i, { estimated_cases: Math.max(0, Number(e.target.value) || 0) })}
                  style={{ width: 70, background: 'rgba(var(--c-input-rgb),0.5)', color: 'var(--c-text)', border: '1px solid rgba(var(--c-hover-rgb),0.08)' }}
                  title="预计用例数"
                />
                <button className="ghost" disabled={disabled} style={{ padding: '2px 6px' }}
                        onClick={() => setExpandedIdx(expanded ? -1 : i)}
                        title="编辑描述">
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3 }}>
                    {expanded ? 'expand_less' : 'expand_more'}
                  </span>
                </button>
                <button className="ghost" disabled={disabled || i === 0} style={{ padding: '2px 6px' }}
                        onClick={() => moveUnit(i, -1)} title="上移">
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3 }}>arrow_upward</span>
                </button>
                <button className="ghost" disabled={disabled || i === units.length - 1} style={{ padding: '2px 6px' }}
                        onClick={() => moveUnit(i, 1)} title="下移">
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3 }}>arrow_downward</span>
                </button>
                <button className="ghost" disabled={disabled} style={{ padding: '2px 6px', color: 'var(--c-bad-strong)' }}
                        onClick={() => removeUnit(i)} title="删除">
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3 }}>close</span>
                </button>
              </div>
              {expanded && (
                <textarea
                  value={u.description}
                  disabled={disabled}
                  onChange={e => updateUnit(i, { description: e.target.value })}
                  placeholder="模块描述（可选，AI 生成时会参考）"
                  rows={2}
                  style={{ width: '100%', marginTop: 6, fontSize: 12, background: 'rgba(var(--c-input-rgb),0.5)', color: 'var(--c-text)', border: '1px solid rgba(var(--c-hover-rgb),0.08)' }}
                />
              )}
            </div>
          );
        })}
      </div>

      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
        <div className="row" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <button className="ghost" onClick={addUnit} disabled={disabled} style={{ padding: '4px 10px', fontSize: 12 }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 2 }}>add</span>
            添加模块
          </button>
          {!reviewMode && (
            <label className="muted" style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
              并发：
              <select
                value={maxParallel}
                disabled={disabled}
                onChange={e => setMaxParallel(Number(e.target.value) || 1)}
                style={{ padding: '2px 6px', fontSize: 12 }}
              >
                <option value={1}>1（串行，推荐）</option>
                <option value={2}>2</option>
                <option value={3}>3</option>
                <option value={4}>4</option>
              </select>
            </label>
          )}
        </div>
        <div className="row" style={{ gap: 6 }}>
          <button className="ghost" onClick={onCancel} disabled={disabled} style={{ padding: '4px 12px', fontSize: 12 }}>
            取消
          </button>
          <button
            className="primary"
            onClick={() => onConfirm(units, { max_parallel: maxParallel })}
            disabled={!canConfirm()}
            style={{ padding: '4px 14px', fontSize: 12 }}
          >
            {reviewMode ? (
              <>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>rate_review</span>
                下一步：模块评审
              </>
            ) : (
              <>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>play_arrow</span>
                开始生成（{units.length} 个模块）
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
