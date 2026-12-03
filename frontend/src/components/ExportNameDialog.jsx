import React, { useEffect, useRef, useState } from 'react';

const INVALID_FILENAME_CHARS = /[\\/:*?"<>|\r\n\t]/g;

/**
 * 导出命名弹窗（bug单#3）：单文件导出前确认下载文件名。
 * 仅影响保存到本地的文件名，不改变库内文件名。
 *
 * 用法：
 *   const [requestExportName, exportDialog] = useExportNameDialog();
 *   requestExportName('默认名.xlsx', (name) => api.downloadOutput(project, kind, file, name));
 *   return (<> ... {exportDialog} </>);
 */
export function useExportNameDialog() {
  // bug单#16：opts 可自定义标题/说明/确认按钮/错误前缀（另存为新文件等非下载场景），不传保持导出默认
  const [req, setReq] = useState(null); // { defaultName, action(name), onCancel?, title?, desc?, confirmLabel?, errorPrefix? }
  const requestExportName = (defaultName, action, onCancel = null, opts = null) =>
    setReq({ defaultName: String(defaultName || ''), action, onCancel, ...(opts || {}) });
  const dialog = <ExportNameDialog req={req} onClose={() => setReq(null)} />;
  return [requestExportName, dialog];
}

export default function ExportNameDialog({ req, onClose }) {
  const [name, setName] = useState('');
  const inputRef = useRef(null);

  useEffect(() => {
    if (req) {
      setName(req.defaultName || '');
      const t = setTimeout(() => {
        inputRef.current?.focus();
        inputRef.current?.select();
      }, 60);
      return () => clearTimeout(t);
    }
  }, [req]);

  if (!req) return null;

  function close() {
    req.onCancel?.();
    onClose();
  }

  function confirm() {
    const clean = (name || '').trim().replace(INVALID_FILENAME_CHARS, '_');
    if (!clean) return;
    onClose();
    // 异常统一在这里兜底提示，调用方的 action 无需再包 try/catch
    Promise.resolve().then(() => req.action(clean))
      .catch(e => alert((req.errorPrefix || '下载失败：') + (e.message || e)));
  }

  function onKey(e) {
    if (e.key === 'Enter') { e.preventDefault(); confirm(); }
    if (e.key === 'Escape') { e.preventDefault(); close(); }
  }

  return (
    <div
      style={{
        position: 'fixed', inset: 0, zIndex: 1000, display: 'flex',
        alignItems: 'center', justifyContent: 'center',
        background: 'rgba(var(--c-shadow-rgb),0.55)', backdropFilter: 'blur(4px)',
      }}
      onMouseDown={e => { if (e.target === e.currentTarget) close(); }}
    >
      <div
        className="card"
        style={{
          width: 420, maxWidth: '92vw', padding: 20,
          background: 'var(--c-border-soft)', border: '1px solid var(--c-scroll)',
          borderRadius: 16, boxShadow: '0 20px 60px rgba(var(--c-shadow-rgb),0.5)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
          <span className="mi" style={{ color: 'var(--c-primary)', fontSize: 18 }}>{req.icon || 'file_download'}</span>
          <div style={{ fontWeight: 700, fontSize: 15 }}>{req.title || '导出文件'}</div>
        </div>
        <div className="muted" style={{ fontSize: 12, marginBottom: 12 }}>
          {req.desc || '输入下载文件名（仅影响保存到本地的文件名）'}
        </div>
        <input
          ref={inputRef}
          value={name}
          onChange={e => setName(e.target.value)}
          onKeyDown={onKey}
          placeholder="文件名"
          style={{
            width: '100%', padding: '8px 12px', borderRadius: 8,
            border: '1px solid var(--c-scroll)', background: 'rgba(var(--c-input-rgb),0.6)',
            color: 'var(--c-text)', fontSize: 14, outline: 'none', boxSizing: 'border-box',
          }}
        />
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 16 }}>
          <button className="ghost" onClick={close} style={{ padding: '6px 14px', fontSize: 13 }}>
            取消
          </button>
          <button className="primary" onClick={confirm} style={{ padding: '6px 14px', fontSize: 13 }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>{req.confirmIcon || 'download'}</span>
            {req.confirmLabel || '导出'}
          </button>
        </div>
      </div>
    </div>
  );
}
