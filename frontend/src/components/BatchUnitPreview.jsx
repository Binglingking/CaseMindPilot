import React, { useMemo, useState } from 'react';
import { useExportNameDialog } from './ExportNameDialog.jsx';
import TestCaseTable from './TestCaseTable.jsx';
import XMindTree from './XMindTree.jsx';
import CaseEditorTable from './CaseEditorTable.jsx';
import XMindTreeEditor from './XMindTreeEditor.jsx';
import ErrorBoundary from './ErrorBoundary.jsx';
import { api } from '../api.js';

/**
 * 批次单模块文件预览弹窗（bug单#16 起支持在线编辑）。
 * 原先 Results.jsx 与 Chat.jsx 各有一份几乎相同的实现，抽为共享组件。
 *
 * 编辑结果**另存为新文件**进入 AI 用例库（kind = 批次 kind），原批次文件不受影响，
 * 批次的合并 Excel / zip / .xmind 下载仍基于原文件。
 *
 * props:
 *  - project: 当前项目
 *  - name: 展示名（如模块名或 output_file）
 *  - kind: 'testcase' | 'xmind'
 *  - content: 文件原始文本（testcase 为 JSON 字符串，xmind 为 markdown）
 *  - onClose()
 *  - onSaved?(newName): 另存成功后回调（Results 用它刷新列表）
 */
export default function BatchUnitPreview({ project, name, kind, content, onClose, onSaved }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedName, setSavedName] = useState(null);
  const [requestExportName, exportDialog] = useExportNameDialog();

  // testcase：解析 JSON 得到 document（顶层，保留 unit_id 等）与 cases
  const parsed = useMemo(() => {
    if (kind !== 'testcase') return null;
    try {
      const obj = JSON.parse(content || '{}');
      const cases = Array.isArray(obj) ? obj : (obj.cases || []);
      return { document: Array.isArray(obj) ? { cases } : obj, cases };
    } catch {
      return null;
    }
  }, [kind, content]);

  const [draftCases, setDraftCases] = useState(() => (parsed ? structuredClone(parsed.cases) : []));
  const [draftMd, setDraftMd] = useState(() => String(content || ''));

  const editable = kind === 'xmind' || !!parsed;

  function startEdit() {
    setSavedName(null);
    setDraftCases(parsed ? structuredClone(parsed.cases) : []);
    setDraftMd(String(content || ''));
    setEditing(true);
  }

  function defaultNewName() {
    const stem = String(name || 'edited').replace(/\.[^.]+$/, '');
    return kind === 'xmind' ? `${stem}_编辑版.md` : `${stem}_编辑版.json`;
  }

  function save() {
    const srcStem = String(name || 'edited').replace(/\.[^.]+$/, '');
    const payload = kind === 'xmind'
      ? { markdown: draftMd }
      : { document: parsed?.document ?? undefined, cases: draftCases };
    requestExportName(defaultNewName(), async (newName) => {
      setSaving(true);
      try {
        await api.saveOutputAs(project, kind, String(name || ''), newName, payload);
        setSavedName(newName);
        setEditing(false);
        onSaved?.(newName);
      } finally {
        setSaving(false);
      }
    }, null, {
      title: '另存为新文件',
      desc: `编辑结果将另存为新文件「${srcStem}」保存到 AI 用例库，原文件保持不变`,
      confirmLabel: '保存',
      confirmIcon: 'save',
      errorPrefix: '保存失败：',
      icon: 'save',
    });
  }

  return (
    <div
      className="image-viewer-overlay"
      onClick={editing ? undefined : onClose}
      style={{ background: 'rgba(8,6,12,0.85)', zIndex: 1100 }}
    >
      <div
        className="card"
        onClick={e => e.stopPropagation()}
        style={{
          padding: 16, maxWidth: '92vw', maxHeight: '88vh',
          width: 1100, display: 'flex', flexDirection: 'column', gap: 10,
        }}
      >
        <div className="row" style={{ justifyContent: 'space-between' }}>
          <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <span className="mi" style={{ verticalAlign: -3, color: kind === 'testcase' ? 'var(--c-primary)' : 'var(--c-warn)' }}>
              {kind === 'testcase' ? 'fact_check' : 'account_tree'}
            </span>
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</span>
            {kind === 'testcase' && parsed && (
              <span className="muted" style={{ fontSize: 12, marginLeft: 8, flexShrink: 0 }}>· {parsed.cases.length} 条用例</span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
            {editable && !editing && (
              <button className="ghost" onClick={startEdit} style={{ padding: '2px 10px', fontSize: 12 }}>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>edit</span>
                编辑
              </button>
            )}
            {editing && (
              <>
                <button className="ghost" onClick={() => setEditing(false)} style={{ padding: '2px 10px', fontSize: 12 }}>
                  取消编辑
                </button>
                <button className="primary" onClick={save} disabled={saving} style={{ padding: '2px 10px', fontSize: 12 }}>
                  <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>save</span>
                  {saving ? '保存中…' : '另存为新文件'}
                </button>
              </>
            )}
            <button className="ghost" onClick={onClose} style={{ padding: '2px 8px' }}>
              <span className="mi" style={{ fontSize: 16, verticalAlign: -3 }}>close</span>
            </button>
          </div>
        </div>

        {savedName && (
          <div style={{
            fontSize: 12.5, color: 'var(--c-ok)', padding: '6px 10px', borderRadius: 8,
            background: 'rgba(var(--c-ok-rgb),0.1)', border: '1px solid rgba(var(--c-ok-rgb),0.3)',
          }}>
            ✓ 已另存为「{savedName}」，可在「输出与导出」页查看、导出
          </div>
        )}
        {editing && (
          <div className="muted" style={{ fontSize: 12 }}>
            编辑不会改动原文件；点击「另存为新文件」后编辑结果进入 AI 用例库
          </div>
        )}

        <div style={{ flex: 1, overflow: 'auto', padding: '4px 2px' }}>
          <ErrorBoundary>
            {kind === 'testcase' && !editing && parsed && <TestCaseTable cases={parsed.cases} />}
            {kind === 'testcase' && !editing && !parsed && (
              <textarea
                value={content} readOnly
                style={{ width: '100%', minHeight: 400, fontFamily: 'monospace', fontSize: 12, background: 'rgba(var(--c-input-rgb),0.7)' }}
              />
            )}
            {kind === 'testcase' && editing && <CaseEditorTable cases={draftCases} onChange={setDraftCases} />}
            {kind === 'xmind' && !editing && <XMindTree markdown={content || ''} />}
            {kind === 'xmind' && editing && <XMindTreeEditor markdown={draftMd} onChange={setDraftMd} />}
          </ErrorBoundary>
        </div>

        {!editing && (
          <div className="row" style={{ justifyContent: 'flex-end', gap: 6 }}>
            <button
              className="ghost"
              onClick={() => {
                navigator.clipboard?.writeText(content).then(
                  () => alert('已复制原始内容到剪贴板'),
                  () => alert('复制失败'),
                );
              }}
              style={{ padding: '4px 12px', fontSize: 12 }}
            >
              <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>content_copy</span>
              复制原始内容
            </button>
          </div>
        )}
      </div>
      {exportDialog}
    </div>
  );
}