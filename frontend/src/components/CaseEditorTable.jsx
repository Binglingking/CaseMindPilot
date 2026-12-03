import React, { useState } from 'react';

/**
 * 可编辑测试用例表（bug单#16 在线编辑）。
 * 受控组件：父级持有 cases 草稿，本组件只负责编辑交互并回调 onChange(newCases)。
 * 保存策略由父级决定（另存为新文件，原文件不动），因此删除/移动无需二次确认。
 *
 * 用法：<CaseEditorTable cases={draftCases} onChange={setDraftCases} />
 */

// 兼容多种 steps 形态：字符串 / {action, data} 字典（历史/批次用例）→ 纯文本
function stepText(s) {
  if (s == null) return '';
  if (typeof s === 'object') {
    return [s.action ?? s.text ?? s.desc, s.data]
      .filter(x => x != null && String(x).trim() !== '')
      .join(' ').trim();
  }
  return String(s).replace(/^\s*\d+[.、)]\s*/, '').trim();
}

function listToText(v) {
  if (Array.isArray(v)) return v.map(stepText).filter(Boolean).join('\n');
  return String(v ?? '');
}

function textToList(text) {
  return String(text || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
}

const INPUT_STYLE = {
  width: '100%', padding: '6px 10px', borderRadius: 8,
  border: '1px solid var(--c-scroll)', background: 'rgba(var(--c-input-rgb),0.6)',
  color: 'var(--c-text)', fontSize: 13, outline: 'none', boxSizing: 'border-box',
};
const TEXTAREA_STYLE = {
  ...INPUT_STYLE, resize: 'vertical', lineHeight: 1.6, fontFamily: 'inherit',
};
const LABEL_STYLE = { fontSize: 11, color: 'var(--c-text-3)', marginBottom: 4, fontWeight: 600 };

function CaseEditDialog({ caseData, onSave, onClose }) {
  const [name, setName] = useState(caseData?.name || caseData?.title || '');
  const [catalog, setCatalog] = useState(caseData?.catalog || '');
  const [module, setModule] = useState(caseData?.module || '');
  const [subItem, setSubItem] = useState(caseData?.sub_item || '');
  const [priority, setPriority] = useState(caseData?.priority || '');
  const [typeVal, setTypeVal] = useState(caseData?.category || caseData?.type || '');
  const [preText, setPreText] = useState(listToText(caseData?.preconditions));
  const [steps, setSteps] = useState(() => {
    const raw = Array.isArray(caseData?.steps) ? caseData.steps : [];
    const list = raw.map(stepText).filter(Boolean);
    return list.length ? list : [''];
  });
  const [expectedText, setExpectedText] = useState(listToText(caseData?.expected_result ?? caseData?.expected));

  function save() {
    const cleanName = name.trim();
    if (!cleanName) return;
    const cleanSteps = steps.map(s => s.trim()).filter(Boolean);
    const next = {
      ...caseData,
      catalog: catalog.trim(), module: module.trim(), sub_item: subItem.trim(),
      name: cleanName, priority: priority.trim(), type: typeVal.trim(),
      preconditions: textToList(preText),
      steps: cleanSteps,
      expected: textToList(expectedText),
    };
    // 与 md_to_cases 生成的同义字段保持同步（仅原对象已有才写，避免给生成 JSON 加冗余键）
    if ('title' in caseData) next.title = cleanName;
    if ('category' in caseData) next.category = typeVal.trim();
    if ('expected_result' in caseData) next.expected_result = next.expected;
    onSave(next);
  }

  const setStep = (i, v) => setSteps(prev => prev.map((s, j) => (j === i ? v : s)));
  const moveStep = (i, d) => setSteps(prev => {
    const j = i + d;
    if (j < 0 || j >= prev.length) return prev;
    const next = [...prev];
    [next[i], next[j]] = [next[j], next[i]];
    return next;
  });

  return (
    <div
      style={{
        position: 'fixed', inset: 0, zIndex: 1200, display: 'flex',
        alignItems: 'center', justifyContent: 'center', padding: 20,
        background: 'rgba(var(--c-shadow-rgb),0.6)', backdropFilter: 'blur(3px)',
      }}
      onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div
        className="card"
        style={{
          width: 760, maxWidth: '94vw', maxHeight: '88vh', overflowY: 'auto',
          padding: 20, borderRadius: 14,
          background: 'var(--c-border-soft)', border: '1px solid var(--c-scroll)',
          boxShadow: '0 20px 60px rgba(var(--c-shadow-rgb),0.5)',
        }}
        onMouseDown={e => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
          <span className="mi" style={{ color: 'var(--c-primary)', fontSize: 18 }}>edit_note</span>
          <div style={{ fontWeight: 700, fontSize: 15 }}>编辑用例</div>
          <div style={{ flex: 1 }} />
          <button className="icon-btn" onClick={onClose} title="关闭"><span className="mi">close</span></button>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            <div style={LABEL_STYLE}>用例名称 <span style={{ color: 'var(--c-bad-soft)' }}>*</span></div>
            <input
              value={name} onChange={e => setName(e.target.value)} autoFocus
              placeholder="必填" style={INPUT_STYLE}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); save(); } }}
            />
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 10 }}>
            <div><div style={LABEL_STYLE}>目录</div>
              <input value={catalog} onChange={e => setCatalog(e.target.value)} style={INPUT_STYLE} /></div>
            <div><div style={LABEL_STYLE}>模块</div>
              <input value={module} onChange={e => setModule(e.target.value)} style={INPUT_STYLE} /></div>
            <div><div style={LABEL_STYLE}>子项</div>
              <input value={subItem} onChange={e => setSubItem(e.target.value)} style={INPUT_STYLE} /></div>
            <div><div style={LABEL_STYLE}>优先级</div>
              <input value={priority} onChange={e => setPriority(e.target.value)} placeholder="P0/P1/P2" style={INPUT_STYLE} /></div>
            <div><div style={LABEL_STYLE}>类型</div>
              <input value={typeVal} onChange={e => setTypeVal(e.target.value)} placeholder="功能/边界/异常" style={INPUT_STYLE} /></div>
          </div>
          <div>
            <div style={LABEL_STYLE}>前置条件（一行一条）</div>
            <textarea value={preText} onChange={e => setPreText(e.target.value)} rows={2} style={TEXTAREA_STYLE} />
          </div>
          <div>
            <div style={{ ...LABEL_STYLE, display: 'flex', alignItems: 'center', gap: 6 }}>
              用例步骤（{steps.filter(s => s.trim()).length} 步）
              <button className="ghost" style={{ padding: '1px 8px', fontSize: 11, marginLeft: 'auto' }}
                onClick={() => setSteps(prev => [...prev, ''])}>
                <span className="mi" style={{ fontSize: 12, verticalAlign: -1, marginRight: 2 }}>add</span>
                添加步骤
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {steps.map((s, i) => (
                <div key={i} style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
                  <span className="mono" style={{ color: 'var(--c-text-4)', fontSize: 12, paddingTop: 7, minWidth: 18 }}>{i + 1}.</span>
                  <textarea
                    value={s} onChange={e => setStep(i, e.target.value)} rows={1}
                    style={{ ...TEXTAREA_STYLE, minHeight: 32 }}
                  />
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    <button className="icon-btn" style={{ padding: 2 }} disabled={i === 0}
                      onClick={() => moveStep(i, -1)} title="上移"><span className="mi" style={{ fontSize: 13 }}>arrow_upward</span></button>
                    <button className="icon-btn" style={{ padding: 2 }} disabled={i === steps.length - 1}
                      onClick={() => moveStep(i, 1)} title="下移"><span className="mi" style={{ fontSize: 13 }}>arrow_downward</span></button>
                  </div>
                  <button className="icon-btn" style={{ padding: 2, color: 'var(--c-bad-soft)' }}
                    onClick={() => setSteps(prev => prev.filter((_, j) => j !== i))} title="删除步骤">
                    <span className="mi" style={{ fontSize: 13 }}>close</span>
                  </button>
                </div>
              ))}
            </div>
          </div>
          <div>
            <div style={LABEL_STYLE}>预期结果（一行一条）</div>
            <textarea value={expectedText} onChange={e => setExpectedText(e.target.value)} rows={2} style={TEXTAREA_STYLE} />
          </div>
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 16 }}>
          <button className="ghost" onClick={onClose} style={{ padding: '6px 14px', fontSize: 13 }}>取消</button>
          <button className="primary" onClick={save} disabled={!name.trim()} style={{ padding: '6px 14px', fontSize: 13 }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>check</span>
            保存
          </button>
        </div>
      </div>
    </div>
  );
}

function blankCase() {
  return {
    catalog: '', module: '', sub_item: '', name: '',
    preconditions: [], steps: [], expected: [],
    priority: '', type: '',
  };
}

export default function CaseEditorTable({ cases = [], onChange }) {
  const [editingIdx, setEditingIdx] = useState(null);
  const [currentPage, setCurrentPage] = useState(1);
  const pageSize = 20;

  React.useEffect(() => { setCurrentPage(1); }, [cases.length]);

  const totalPages = Math.max(1, Math.ceil(cases.length / pageSize));
  const page = Math.min(currentPage, totalPages);
  const startIndex = (page - 1) * pageSize;
  const pageCases = cases.slice(startIndex, startIndex + pageSize);

  function patch(idx, next) {
    onChange(cases.map((c, i) => (i === idx ? next : c)));
    setEditingIdx(null);
  }
  function remove(idx) {
    onChange(cases.filter((_, i) => i !== idx));
  }
  function move(idx, d) {
    const j = idx + d;
    if (j < 0 || j >= cases.length) return;
    const next = [...cases];
    [next[idx], next[j]] = [next[j], next[idx]];
    onChange(next);
  }
  function add() {
    onChange([...cases, blankCase()]);
    setEditingIdx(cases.length);
  }

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
        <span className="muted" style={{ fontSize: 12.5 }}>共 {cases.length} 条用例 · 点击行编辑</span>
        <button className="ghost" style={{ padding: '3px 10px', fontSize: 12, marginLeft: 'auto' }} onClick={add}>
          <span className="mi" style={{ fontSize: 13, verticalAlign: -2, marginRight: 4 }}>add</span>
          新增用例
        </button>
      </div>
      {cases.length === 0 ? (
        <div className="muted" style={{ padding: 24, textAlign: 'center' }}>
          暂无用例，点击「新增用例」添加
        </div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%' }}>
            <thead>
              <tr>
                <th style={{ width: 40 }}>#</th>
                <th>用例名称</th>
                <th style={{ width: 180 }}>模块 / 子项</th>
                <th style={{ width: 64 }}>优先级</th>
                <th style={{ width: 56 }}>步骤数</th>
                <th style={{ width: 130 }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {pageCases.map((c, i) => {
                const idx = startIndex + i;
                return (
                  <tr
                    key={idx}
                    style={{ cursor: 'pointer' }}
                    onClick={() => setEditingIdx(idx)}
                    onMouseEnter={e => { e.currentTarget.style.background = 'rgba(var(--c-primary-rgb),0.06)'; }}
                    onMouseLeave={e => { e.currentTarget.style.background = 'transparent'; }}
                  >
                    <td className="mono" style={{ color: 'var(--c-text-4)' }}>{idx + 1}</td>
                    <td>
                      <span style={{ fontWeight: 500 }}>{c.name || c.title || <span className="muted">（未命名）</span>}</span>
                      {c.uncertain ? <span className="tag warn" style={{ marginLeft: 6 }}>⚠</span> : null}
                    </td>
                    <td style={{ color: 'var(--c-text-2)', fontSize: 12 }}>{c.module || '-'} / {c.sub_item || '-'}</td>
                    <td>{c.priority ? <span className="tag warn">{c.priority}</span> : '-'}</td>
                    <td style={{ color: 'var(--c-text-2)' }}>
                      {Array.isArray(c.steps) ? c.steps.length : (c.steps ? 1 : 0)}
                    </td>
                    <td onClick={e => e.stopPropagation()}>
                      <div style={{ display: 'flex', gap: 2 }}>
                        <button className="icon-btn" onClick={() => setEditingIdx(idx)} title="编辑">
                          <span className="mi" style={{ fontSize: 13 }}>edit</span>
                        </button>
                        <button className="icon-btn" onClick={() => move(idx, -1)} disabled={idx === 0} title="上移">
                          <span className="mi" style={{ fontSize: 13 }}>arrow_upward</span>
                        </button>
                        <button className="icon-btn" onClick={() => move(idx, 1)} disabled={idx === cases.length - 1} title="下移">
                          <span className="mi" style={{ fontSize: 13 }}>arrow_downward</span>
                        </button>
                        <button className="icon-btn" style={{ color: 'var(--c-bad-soft)' }} onClick={() => remove(idx)} title="删除">
                          <span className="mi" style={{ fontSize: 13 }}>close</span>
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {totalPages > 1 && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 12, borderTop: '1px solid var(--c-border-soft)', paddingTop: 10 }}>
          <span className="muted" style={{ fontSize: 12 }}>第 {page} / {totalPages} 页</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="ghost" disabled={page <= 1} onClick={() => setCurrentPage(p => p - 1)} style={{ padding: '3px 10px', fontSize: 12 }}>上一页</button>
            <button className="ghost" disabled={page >= totalPages} onClick={() => setCurrentPage(p => p + 1)} style={{ padding: '3px 10px', fontSize: 12 }}>下一页</button>
          </div>
        </div>
      )}
      {editingIdx != null && cases[editingIdx] != null && (
        <CaseEditDialog
          caseData={cases[editingIdx]}
          onSave={next => patch(editingIdx, next)}
          onClose={() => setEditingIdx(null)}
        />
      )}
    </div>
  );
}