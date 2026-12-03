import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import useWorkbenchFocus from '../workbench/useWorkbenchFocus.js';
import { api } from '../api.js';
import { FileText, Folder, FolderOpen, FolderPlus, Network, Table2, UploadCloud } from 'lucide-react';
import EmptyState from '../components/EmptyState.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { Glyph, Panel, PanelHeading, RowTitle, ScrollTable, SearchField, SectionNav } from '../components/Workspace.jsx';
import { useProject } from '../store.js';
import LegacyExcelMappingDialog from '../components/LegacyExcelMappingDialog.jsx';
import LegacyCaseTable from '../components/LegacyCaseTable.jsx';
import LegacyXMindTreeView from '../components/LegacyXMindTreeView.jsx';
import AnalysisProgressPanel from '../components/AnalysisProgressPanel.jsx';
import useAnalysisProgress from '../hooks/useAnalysisProgress.js';
import AiModelSelect, { useScopedLLM } from '../components/AiModelSelect.jsx';

function formatSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '-';
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

function formatTime(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return '-';
  try { return new Date(n * 1000).toLocaleString(); } catch { return '-'; }
}

const EXT_COLORS = {
  '.pdf':  { bg: 'rgba(var(--c-bad-soft-rgb),0.14)', fg: 'var(--c-bad-soft)' },
  '.docx': { bg: 'var(--ui-wash)', fg: 'var(--c-primary)' },
  '.md':   { bg: 'rgba(var(--c-ok-rgb),0.14)', fg: 'var(--c-ok)' },
  '.markdown': { bg: 'rgba(var(--c-ok-rgb),0.14)', fg: 'var(--c-ok)' },
  '.txt':  { bg: 'rgba(203,196,210,0.12)', fg: 'var(--c-text-2)' },
  '.xmind': { bg: 'rgba(var(--c-warn-rgb),0.14)', fg: 'var(--c-warn)' },
  '.json': { bg: 'var(--ui-wash)', fg: 'var(--c-primary)' },
  '.xlsx': { bg: 'rgba(var(--c-ok-rgb),0.14)', fg: 'var(--c-ok)' },
};

function ExtTag({ ext, count }) {
  const c = EXT_COLORS[ext] || { bg: 'rgba(var(--c-primary-rgb),0.12)', fg: 'var(--c-primary)' };
  return (
    <span className="tag mono" style={{ background: c.bg, color: c.fg, marginRight: 6, marginBottom: 4 }}>
      {ext.replace('.', '').toUpperCase()} · {count}
    </span>
  );
}

function ScanStream({ title, lines, running, onCollapse, collapsed }) {
  const bodyRef = useRef(null);
  useEffect(() => {
    if (bodyRef.current && !collapsed) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [lines, collapsed]);
  return (
    <div className="card" style={{ margin: '0 0 16px 0', border: '1px solid rgba(var(--c-primary-rgb),0.2)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="mi" style={{
            color: 'var(--c-primary)', fontSize: 18,
            animation: running ? 'pulse 1.4s infinite' : 'none',
          }}>auto_awesome</span>
          <span style={{ fontWeight: 600 }}>{title}</span>
          {running
            ? <span className="tag info">扫描中…</span>
            : <span className="tag ok">完成 · {lines.length} 条</span>}
        </div>
        <button className="ghost" style={{ padding: '4px 10px', fontSize: 12 }} onClick={onCollapse}>
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
            {collapsed ? 'unfold_more' : 'unfold_less'}
          </span>
          {collapsed ? '展开' : '收起'}
        </button>
      </div>
      {!collapsed && (
        <pre
          ref={bodyRef}
          className="thinking-body"
          style={{ marginTop: 10, maxHeight: 220, fontSize: 12 }}
        >
          {lines.length === 0 ? '准备扫描…' : lines.join('\n')}
        </pre>
      )}
    </div>
  );
}

function FolderFiles({ project, folder, onRemove, onOpenFile, embedded }) {
  const [query, setQuery] = useState('');
  const [result, setResult] = useState({ files: null, error: '' });
  useEffect(() => {
    let alive = true;
    setResult({ files: null, error: '' });
    api.listFolderFiles(project, folder.path).then(data => {
      if (alive) setResult({ files: data.files || [], error: '' });
    }).catch(error => { if (alive) setResult({ files: [], error: error.message || String(error) }); });
    return () => { alive = false; };
  }, [project, folder.path, folder.file_count, folder.total_size]);
  const visible = result.files?.filter(file => `${file.name || ''} ${file.rel_path || ''}`.toLowerCase().includes(query.trim().toLowerCase()));
  const content = <>
    <PanelHeading title={folder.path.split(/[\\/]/).filter(Boolean).at(-1) || folder.path} description={folder.path} actions={<button type="button" className="danger-ghost" onClick={() => onRemove(folder.path)}>移除目录</button>} />
    <div className="ui-toolbar folder-file-toolbar">
      <SearchField value={query} onChange={setQuery} placeholder="按文件名筛选…" />
      <span className="ui-note" role="status">{query.trim() && visible ? `${visible.length} / ` : ''}{folder.file_count ?? 0} 个文件 · {formatSize(folder.total_size)}</span>
    </div>
    {result.error ? <p className="ui-notice ui-notice-error" role="alert">{result.error}</p> : result.files === null ? <p className="ui-note" role="status">正在读取文档…</p> : visible.length ? <ScrollTable label="需求文档">
      <table className="ui-table document-table"><thead><tr><th>文件名</th><th>大小</th><th>更新时间</th><th>操作</th></tr></thead><tbody>{visible.map((file, index) => <tr key={file.abs_path || index}>
        <td>
          <RowTitle title={file.name || '—'} description={file.rel_path !== file.name ? file.rel_path : undefined} icon={FileText} />
          {Number(file.mtime) > 0 && <span className="folder-mobile-time">{formatTime(file.mtime)}</span>}
        </td>
        <td>{formatSize(file.size)}</td>
        <td>{formatTime(file.mtime)}</td>
        <td><button type="button" className="btn-sm" aria-label={`打开 ${file.name || '文档'}`} onClick={() => onOpenFile(file.abs_path, file.name)}>打开</button></td>
      </tr>)}</tbody></table>
    </ScrollTable> : <EmptyState message={query ? '没有匹配的文档' : '该目录下无支持格式的文件'} icon="description" />}
    {Object.keys(folder.by_ext || {}).length > 0 && <div className="ui-actions folder-file-types">{Object.entries(folder.by_ext).sort((left, right) => right[1] - left[1]).map(([ext, count]) => <ExtTag key={ext} ext={ext} count={count} />)}</div>}
  </>;
  return embedded ? <section className="folder-files">{content}</section> : <Panel>{content}</Panel>;
}

export function RequirementsTab({ project, focus, workbenchView }) {
  const [folders, setFolders] = useState(null);
  const [selectedPath, setSelectedPath] = useState('');
  const [path, setPath] = useState('');
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [scan, setScan] = useState(null);
  const [drag, setDrag] = useState(false);
  const streamTimer = useRef(null);
  const fileInputRef = useRef(null);
  const uploadButtonRef = useRef(null);
  const directoryInputRef = useRef(null);
  useWorkbenchFocus(uploadButtonRef, focus === 'upload-documents' && Boolean(project));
  useWorkbenchFocus(directoryInputRef, focus === 'register-folder');

  async function refresh() {
    setErr('');
    if (!project) { setFolders([]); return; }
    try {
      const r = await api.listFolders(project);
      setFolders(r.folders || []);
    } catch (e) { setErr(String(e.message || e)); }
  }
  useEffect(() => { refresh(); }, [project]);

  function stopStream() {
    if (streamTimer.current) { clearInterval(streamTimer.current); streamTimer.current = null; }
  }
  useEffect(() => stopStream, []);

  function streamLines(newLines, onDone) {
    stopStream();
    let i = 0;
    streamTimer.current = setInterval(() => {
      const take = newLines.slice(i, i + 3);
      if (take.length === 0) {
        stopStream();
        setScan(s => s ? { ...s, running: false } : s);
        onDone?.();
        return;
      }
      i += take.length;
      setScan(s => s ? { ...s, lines: [...s.lines, ...take] } : s);
    }, 40);
  }

  async function add() {
    setMsg(''); setErr('');
    if (!project) { setErr('请先选择项目'); return; }
    if (!path.trim()) { setErr('请输入本地路径'); return; }
    const p = path.trim();
    setBusy(true);
    setScan({
      title: `扫描进度 · ${p}`,
      lines: [`▸ 接收路径：${p}`, `▸ 校验目录存在性…`],
      running: true, collapsed: false, path: p,
    });
    try {
      await api.addFolder(project, p);
      setScan(s => s ? { ...s, lines: [...s.lines, '✓ 已注册到项目', '▸ 开始遍历受支持的文件…'] } : s);

      const r = await api.listFolderFiles(project, p);
      const files = r.files || [];
      const lines = [];
      const byExt = {};
      let totalSize = 0;
      files.forEach((f, idx) => {
        byExt[f.ext] = (byExt[f.ext] || 0) + 1;
        totalSize += Number(f.size) || 0;
        lines.push(
          `  [${String(idx + 1).padStart(3, ' ')}/${files.length}] ${f.ext.padEnd(6, ' ')} ` +
          `${(f.rel_path || f.name).padEnd(50, ' ').slice(0, 50)} ${formatSize(f.size)}`
        );
      });
      const summary = [
        '',
        `▸ 遍历完成：共 ${files.length} 个文件 · ${formatSize(totalSize)}`,
        `▸ 格式分布：${Object.entries(byExt).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`${k}×${v}`).join('  ')}`,
        `✓ 扫描完成`,
      ];
      streamLines([...lines, ...summary], async () => {
        setMsg(`已添加：${p}（${files.length} 文件）`);
        setPath('');
        await refresh();
      });
    } catch (e) {
      setErr(String(e.message || e));
      setScan(s => s ? { ...s, lines: [...s.lines, `✗ 失败：${e.message || e}`], running: false } : s);
    }
    setBusy(false);
  }

  async function remove(p) {
    if (!confirm(`移除路径？\n${p}\n（不会删除本地文件）`)) return;
    try {
      await api.removeFolder(project, p);
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function openFile(abs, name) {
    try {
      await api.openFile(project, abs);
      setMsg(`已请求系统打开：${name}`);
      setTimeout(() => setMsg(''), 2000);
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function upload(filesArr) {
    if (!project) { setErr('请先选择项目'); return; }
    if (!filesArr || filesArr.length === 0) return;
    setBusy(true); setErr(''); setMsg('');
    try {
      const r = await api.uploadFiles(project, filesArr);
      const parts = [];
      if (r.uploaded > 0) parts.push(`已上传 ${r.uploaded} 个文件`);
      if (r.skipped > 0) parts.push(`跳过 ${r.skipped} 个（不支持的格式或重复）`);
      setMsg(parts.join(' · ') || '无文件被处理');
      setTimeout(() => setMsg(''), 3000);
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
    setBusy(false);
  }

  const directories = folders || [];
  const totalFiles = directories.reduce((a, f) => a + (Number(f.file_count) || 0), 0);
  const totalSize = directories.reduce((a, f) => a + (Number(f.total_size) || 0), 0);

  const extDist = useMemo(() => {
    const m = {};
    folders?.forEach(f => Object.entries(f.by_ext || {}).forEach(([k, v]) => { m[k] = (m[k] || 0) + v; }));
    const total = Object.values(m).reduce((a, b) => a + b, 0) || 1;
    return Object.entries(m).sort((a, b) => b[1] - a[1]).map(([ext, cnt]) => ({ ext, cnt, pct: cnt / total }));
  }, [folders]);

  const folder = directories.find(item => item.path === selectedPath) || directories[0];
  const feedback = <>
      {msg && <p className="ui-notice" role="status">{msg}</p>}
      {err && <p className="ui-notice ui-notice-error" role="alert">{err}</p>}
      {scan && (
        <ScanStream
          title={scan.title}
          lines={scan.lines}
          running={scan.running}
          collapsed={scan.collapsed}
          onCollapse={() => setScan(s => s ? { ...s, collapsed: !s.collapsed } : s)}
        />
      )}
  </>;
  const registrationForm = (<form className="ui-stack folder-add" onSubmit={event => { event.preventDefault(); if (!busy) add(); }}>
            <input ref={directoryInputRef} type="text" aria-label="本地文件夹绝对路径" placeholder="粘贴本地文件夹绝对路径" value={path} onChange={event => setPath(event.target.value)} />
            <button type="submit" className="btn-primary" disabled={busy || !project || !path.trim()}>添加并扫描</button>
          </form>);
  const uploadBox = (<Panel className={`folder-upload ${drag ? 'drag' : ''}`}>
            <div className="folder-upload-inner" onDragOver={event => { event.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={event => { event.preventDefault(); setDrag(false); if (!busy) upload(Array.from(event.dataTransfer.files || [])); }}>
              <Glyph icon={UploadCloud} />
              <div className="folder-upload-copy"><h3>{workbenchView ? '将需求文档拖到这里' : '上传需求文档'}</h3><p>支持 PDF、Word、Markdown 与纯文本。上传后自动注册到项目 uploads 目录。</p></div>
              <button ref={uploadButtonRef} className="ui-button ui-button-soft" type="button" disabled={busy || !project} onClick={() => fileInputRef.current?.click()}>{busy ? '处理中…' : '选择文件'}</button>
              <input ref={fileInputRef} type="file" hidden multiple accept=".md,.markdown,.docx,.pdf,.txt" onChange={event => { upload(Array.from(event.target.files || [])); event.target.value = ''; }} />
            </div>
          </Panel>);

  if (workbenchView) return <>
    {feedback}
    <div className="knowledge-intake">
      <div>
        {workbenchView === 'upload' && uploadBox}
        {workbenchView === 'register' && <div className="knowledge-form"><h3>登记本地目录</h3><p className="ui-note">输入服务所在电脑上的文件夹绝对路径。</p>{registrationForm}</div>}
        {workbenchView === 'browse' && <label className="knowledge-field">需求目录
          <select value={folder?.path || ''} disabled={!directories.length} onChange={e => setSelectedPath(e.target.value)}>
            {!folder && <option value="">暂无目录</option>}
            {directories.map(item => <option key={item.path} value={item.path}>{item.path}</option>)}
          </select>
        </label>}
      </div>
      {workbenchView !== 'browse' && <aside className="knowledge-sources">
        <h3>已登记目录</h3>
        {directories.slice(0, 3).map(item => <div key={item.path} title={item.path}><Folder size={15} aria-hidden="true" /><span>{item.path.split(/[\\/]/).filter(Boolean).at(-1) || item.path}</span><small>{item.file_count ?? 0} 个文件</small></div>)}
        {!directories.length && <p className="ui-note">{err ? '目录读取失败' : folders === null ? '正在读取目录…' : '当前项目暂无目录'}</p>}
        {directories.length > 0 && <p className="ui-note">共 {directories.length} 个目录 · {totalFiles} 个文件</p>}
      </aside>}
    </div>
    {err && <button type="button" className="btn-sm" onClick={refresh}>重新读取目录</button>}
    {workbenchView === 'browse' && folder && <FolderFiles key={folder.path} project={project} folder={folder} onRemove={remove} onOpenFile={openFile} />}
  </>;
  return (
    <div>
      {feedback}
      <Panel className="folder-browser">
        <aside className="folder-sources" aria-label="需求目录">
          <PanelHeading title="需求目录" />
          <div className="ui-selection-list">{directories.map(item => <button type="button" onClick={() => setSelectedPath(item.path)} key={item.path} aria-pressed={item.path === folder?.path} className="ui-selection-item" title={item.path}>
            <RowTitle title={item.path.split(/[\\/]/).filter(Boolean).at(-1) || item.path} description={`${item.file_count ?? 0} 个文件`} icon={item.path === folder?.path ? FolderOpen : Folder} />
          </button>)}</div>
          {folder && <label className="folder-mobile-picker">选择目录
            <select value={folder.path} onChange={event => setSelectedPath(event.target.value)}>
              {directories.map(item => <option key={item.path} value={item.path}>{item.path.split(/[\\/]/).filter(Boolean).at(-1) || item.path}（{item.file_count ?? 0}）</option>)}
            </select>
          </label>}
          {!directories.length && <p className="ui-note" role="status">{err ? '目录读取失败' : folders === null ? '正在读取目录…' : '暂无目录'}</p>}
          {err && <button type="button" className="btn-sm" onClick={refresh}>重新读取目录</button>}
          <details className="case-more folder-add-details" open={focus === 'register-folder' || undefined}><summary><FolderPlus size={16} aria-hidden="true" />添加本地目录</summary>{registrationForm}</details>
        </aside>
        <div className="folder-main">
          {folder ? <FolderFiles key={folder.path} project={project} folder={folder} onRemove={remove} onOpenFile={openFile} embedded /> : <EmptyState message={project ? '在这里浏览目录中的需求文档。' : '请选择要管理目录的项目。'} icon="folder_open" />}
          {uploadBox}
        </div>
      </Panel>
      {!!directories.length && <details className="case-more document-overview"><summary>目录统计 <span className="ui-note">{directories.length} 个目录 · {totalFiles.toLocaleString()} 个文件 · {formatSize(totalSize)}</span></summary>
      <div className="document-stats">
        <div className="stat-card">
          <div className="stat-label">已添加路径</div>
          <div className="stat-value">{directories.length}</div>
        </div>
        <div className="stat-card">
          <div className="stat-label">总文件数</div>
          <div className="stat-value">{totalFiles.toLocaleString()}</div>
        </div>
        <div className="stat-card">
          <div className="stat-label">文件类型分布</div>
          <div style={{ marginTop: 10 }}>
            {extDist.length === 0 && <span className="muted">—</span>}
            {extDist.map(({ ext, cnt, pct }) => (
              <div key={ext} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                <span className="mono" style={{ width: 44, color: 'var(--c-text-2)', fontSize: 12 }}>{ext.replace('.', '').toUpperCase()}</span>
                <div style={{ flex: 1, height: 6, background: 'rgba(var(--c-hover-rgb),0.06)', borderRadius: 3, overflow: 'hidden' }}>
                  <div style={{
                    width: `${Math.max(pct * 100, 4)}%`, height: '100%',
                    background: 'var(--c-primary)',
                  }} />
                </div>
                <span className="mono" style={{ fontSize: 12, color: 'var(--c-text-3)', width: 50, textAlign: 'right' }}>
                  {cnt.toLocaleString()}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      </details>}
    </div>
  );
}

function LegacyCaseTab({ project, llm, selectedModel, setSelectedModel, defaultModel }) {
  const [files, setFiles] = useState([]);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const [selectedFileId, setSelectedFileId] = useState('');
  const [casesByFid, setCasesByFid] = useState({});
  const [pendingFile, setPendingFile] = useState(null);
  const [mappingStore, setMappingStore] = useState(null);
  const [mappingMgmtOpen, setMappingMgmtOpen] = useState(false);
  const [editingMapping, setEditingMapping] = useState(null);
  const [skipExtract, setSkipExtract] = useState(false);
  const [incremental, setIncremental] = useState(true);
  const fileInputRef = useRef(null);

  const {
    analyzing, setAnalyzing,
    analysisProgress, setAnalysisProgress,
    startProgressPolling, stopProgressPolling,
    pauseAnalysis, resumeAnalysis, cancelAnalysis, clearProgress,
  } = useAnalysisProgress(project);

  async function loadMappingStore() {
    console.log('[LegacyCaseTab] loadMappingStore called', { project });
    try {
      const r = await api.legacyGetColumnMapping(project);
      console.log('[LegacyCaseTab] loadMappingStore result:', r);
      setMappingStore(r || { by_fingerprint: {}, stage_suffixes: [], extra_synonyms: {} });
    } catch (e) { 
      console.error('[LegacyCaseTab] loadMappingStore error:', e);
      setErr(String(e.message || e)); 
    }
  }

  async function openMappingMgmt() {
    console.log('[LegacyCaseTab] openMappingMgmt clicked', { project });
    await loadMappingStore();
    console.log('[LegacyCaseTab] mappingStore loaded:', mappingStore);
    setMappingMgmtOpen(true);
  }

  function editStoredMapping(fp, m) {
    const headers = Object.keys(m.header_to_standard || {});
    setEditingMapping({
      fingerprint: fp,
      headers,
      suggested: m.header_to_standard || {},
    });
  }

  async function saveStoredMapping(payload) {
    const { fingerprint, ...mapping } = payload;
    try {
      await api.legacyConfirmColumnMapping(project, fingerprint, mapping);
      setEditingMapping(null);
      await loadMappingStore();
      setMsg('列映射已更新');
      setTimeout(() => setMsg(''), 2000);
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function refresh() {
    if (!project) { setFiles([]); return; }
    try {
      const r = await api.legacyListCases(project);
      setFiles(r.files || []);
    } catch (e) { setErr(String(e.message || e)); }
  }
  useEffect(() => { refresh(); }, [project]);

  async function uploadOne(file, confirmedMapping = null) {
    setBusy(true); setErr(''); setMsg('');
    try {
      const r = await api.legacyUploadCase(project, file, confirmedMapping);
      if (r.needs_user_confirm) {
        setPendingFile({
          headers: Object.keys(r.column_mapping?.header_to_standard || {}),
          suggested: r.column_mapping?.header_to_standard || {},
          fingerprint: r.fingerprint,
          file,
        });
      } else if (r.already_parsed) {
        setMsg(`已存在相同字节文件，跳过解析 · ${r.case_count} 用例`);
        setTimeout(() => setMsg(''), 2500);
      } else {
        const warn = r.warnings?.length ? `（${r.warnings.length} 条解析告警）` : '';
        setMsg(`已解析 ${r.case_count} 条用例 ${warn}`);
        setTimeout(() => setMsg(''), 3000);
        await refresh();
        // 上传成功后刷新列映射存储
        await loadMappingStore();
      }
    } catch (e) { setErr(String(e.message || e)); }
    setBusy(false);
  }

  async function upload(filesArr) {
    if (!project) { setErr('请先选择项目'); return; }
    if (!filesArr || filesArr.length === 0) return;
    for (const f of filesArr) {
      await uploadOne(f);
    }
  }

  async function confirmMapping(payload) {
    if (!pendingFile) return;
    const { fingerprint, ...mapping } = payload;
    try {
      await api.legacyConfirmColumnMapping(project, fingerprint, mapping);
      // 先更新列映射存储
      await loadMappingStore();
      // 再上传文件（uploadOne内部会再次刷新，但没关系，确保数据最新）
      await uploadOne(pendingFile.file, mapping);
    } catch (e) { setErr(String(e.message || e)); }
    setPendingFile(null);
  }

  async function remove(fid, name) {
    if (!confirm(`删除历史用例 "${name}"？`)) return;
    try {
      await api.legacyDeleteCase(project, fid);
      setCasesByFid(c => { const n = { ...c }; delete n[fid]; return n; });
      if (selectedFileId === fid) setSelectedFileId('');
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function toggle(fid) {
    setSelectedFileId(fid);
    if (!casesByFid[fid]) {
      try {
        const r = await api.legacyGetCaseFile(project, fid);
        setCasesByFid(c => ({ ...c, [fid]: r.cases || [] }));
      } catch (e) { setErr(String(e.message || e)); }
    }
  }

  async function analyze() {
    console.log('[LegacyCaseTab] analyze clicked', { project, llm });
    
    if (!llm?.api_key) { setErr('请先在「设置」填写 API Key'); return; }
    
    // 确认对话框
    let costWarning = '';
    if (skipExtract) {
      costWarning = '即将开始五阶段分析（跳过LLM信号抽取），仅更新风格画像。\n不会产生API费用，是否继续？';
    } else if (incremental) {
      costWarning = '即将开始增量分析，只处理新增或变更的用例/XMind。\n如果之前已分析过大部分数据，费用会很低。是否继续？';
    } else {
      costWarning = '即将开始完整五阶段分析，这将调用多次LLM API。\n预计会产生一定的API费用，是否继续？';
    }
    
    const confirmed = confirm(costWarning);
    if (!confirmed) return;
    
    setAnalyzing(true);
    setBusy(true);
    setErr('');
    setMsg('');
    setAnalysisProgress(null);
    
    try {
      console.log('[LegacyCaseTab] calling api.legacyAnalyze...');
      
      // 启动进度轮询
      startProgressPolling();
      
      const r = await api.legacyAnalyze(project, llm, { 
        skip_extract: skipExtract,
        incremental: incremental && !skipExtract, // 跳过LLM时不需要增量
      });
      console.log('[LegacyCaseTab] analyze result:', r);
      
      let msg = '';
      if (skipExtract) {
        msg = `分析完成（跳过LLM）· 用例 ${r.case_units_count} · 节点 ${r.xmind_leaves_count}`;
      } else if (incremental) {
        msg = `增量分析完成 · 用例 ${r.case_units_count} · 节点 ${r.xmind_leaves_count} · LLM ${r.llm_calls} · 反哺 ${r.inferred_count}`;
      } else {
        msg = `完整分析完成 · 用例 ${r.case_units_count} · 节点 ${r.xmind_leaves_count} · LLM ${r.llm_calls} · 反哺 ${r.inferred_count}`;
      }
      
      setMsg(msg);
      setTimeout(() => setMsg(''), 4000);
      await refresh();
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      clearProgress();
      setBusy(false);
    }
  }

  async function handlePauseAnalysis() {
    try { await pauseAnalysis(); setMsg('分析已暂停'); setTimeout(() => setMsg(''), 2000); }
    catch (e) { setErr('暂停失败: ' + String(e.message || e)); }
  }

  async function handleResumeAnalysis() {
    try { await resumeAnalysis(); setMsg('分析已继续'); setTimeout(() => setMsg(''), 2000); }
    catch (e) { setErr('继续失败: ' + String(e.message || e)); }
  }

  async function handleCancelAnalysis() {
    if (!confirm('确定要取消分析吗？已处理的数据将丢失。')) return;
    try { await cancelAnalysis(); setMsg('分析已取消'); setBusy(false); setTimeout(() => setMsg(''), 2000); }
    catch (e) { setErr('取消失败: ' + String(e.message || e)); }
  }
  
  return (
    <div>
      <Panel className={`folder-upload historic-upload ${drag ? 'drag' : ''}`}>
        <div className="folder-upload-inner"
          onDragOver={event => { event.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={event => { event.preventDefault(); setDrag(false); if (!busy) upload(Array.from(event.dataTransfer.files || [])); }}>
          <Glyph icon={Table2} />
          <div className="folder-upload-copy"><h3>上传历史用例</h3><p>拖入 Excel 文件或选择文件。首次遇到新表头时可确认列映射。</p></div>
          <button className="ui-button ui-button-soft" type="button" disabled={busy || !project} onClick={() => fileInputRef.current?.click()}>选择文件</button>
          <input ref={fileInputRef} type="file" multiple hidden accept=".xlsx,.xls"
            onChange={event => { upload(Array.from(event.target.files || [])); event.target.value = ''; }} />
        </div>
      </Panel>

      <div style={{ display: 'flex', gap: 8, marginBottom: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <AiModelSelect
          value={selectedModel}
          onChange={setSelectedModel}
          defaultModel={defaultModel}
          disabled={busy || files.length === 0}
          title="选择五阶段分析模型"
        />
        <button className="ghost" disabled={busy || files.length === 0} onClick={analyze}>
          <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>auto_awesome</span>
          运行五阶段分析
        </button>
        <button className="ghost" onClick={openMappingMgmt}>
          <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>view_column</span>
          列映射管理
        </button>
        <label className="row" style={{ gap: 6, alignItems: 'center', cursor: 'pointer', marginLeft: 8 }}>
          <input
            type="checkbox"
            checked={incremental && !skipExtract}
            onChange={(e) => {
              // bug单#14：两项互斥（单选），勾选增量时取消跳过LLM
              setIncremental(e.target.checked);
              if (e.target.checked) setSkipExtract(false);
            }}
            disabled={busy}
          />
          <span style={{ fontSize: 12 }} title="只分析新增或变更的用例/XMind，大幅降低API费用">
            增量分析（推荐）
          </span>
        </label>
        <label className="row" style={{ gap: 6, alignItems: 'center', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={skipExtract}
            onChange={(e) => {
              // bug单#14：两项互斥（单选），勾选跳过LLM时取消增量分析
              setSkipExtract(e.target.checked);
              if (e.target.checked) setIncremental(false);
            }}
            disabled={busy}
          />
          <span style={{ fontSize: 12 }} title="跳过LLM信号抽取，仅更新风格画像，不产生API费用">
            跳过LLM（省费模式）
          </span>
        </label>
        <span className="muted" style={{ fontSize: 12, alignSelf: 'center' }}>
          抽取风格画像 + 反哺候选；候选需在「Memory · 反哺审核」内人工确认。
        </span>
      </div>
      
      {/* 进度显示 */}
      {analyzing && (
        <AnalysisProgressPanel
          progress={analysisProgress}
          onPause={handlePauseAnalysis}
          onResume={handleResumeAnalysis}
          onCancel={handleCancelAnalysis}
        />
      )}
      
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="err">{err}</p>}

      <div className="card ui-legacy-table" role="region" aria-label="文件与历史记录" tabIndex={0} style={{ padding: 0, margin: 0 }}>
        <div className="folder-row head" style={{ gridTemplateColumns: '1fr 100px 100px 160px 60px' }}>
          <div>文件名 · @别名</div>
          <div>用例数</div>
          <div>大小</div>
          <div>上传时间</div>
          <div></div>
        </div>
        {files.length === 0 && (
          <div style={{ padding: 32, textAlign: 'center' }} className="muted">
            暂无历史用例 — 上传 .xlsx 后会自动解析与索引。
          </div>
        )}
        {files.map(f => {
          const baseName = (f.name || '').replace(/\.[^.]+$/, '');
          return (
            <div
              key={f.file_id}
              className="folder-row"
              style={{ gridTemplateColumns: '1fr 100px 100px 160px 60px', cursor: 'pointer' }}
              onClick={() => toggle(f.file_id)}
              onMouseEnter={e => e.currentTarget.style.background = 'rgba(var(--c-primary-rgb),0.06)'}
              onMouseLeave={e => e.currentTarget.style.background = 'transparent'}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                <span className="mi" style={{ color: 'var(--c-ok)' }}>table_chart</span>
                <span style={{ fontSize: 13 }}>{f.name}</span>
                <code className="mono" style={{ fontSize: 11, color: 'var(--c-primary)', background: 'rgba(var(--c-primary-rgb),0.08)', padding: '2px 6px', borderRadius: 4 }}>
                  @{baseName}
                </code>
                {f.analyzed && (
                  <span className="tag ok" style={{ fontSize: 11 }} title={`已分析于 ${f.analyzed_at || '未知'}`}>
                    ✓ 已分析
                  </span>
                )}
              </div>
              <div>{f.case_count ?? 0}</div>
              <div>{formatSize(f.size)}</div>
              <div style={{ color: 'var(--c-text-3)', fontSize: 12.5 }}>{f.uploaded_at || '-'}</div>
              <div style={{ textAlign: 'right' }}>
                <button
                  className="danger-ghost"
                  onClick={(e) => { e.stopPropagation(); remove(f.file_id, f.name); }}
                >删除</button>
              </div>
            </div>
          );
        })}
      </div>

      <LegacyExcelMappingDialog
        open={!!pendingFile}
        headers={pendingFile?.headers || []}
        suggested={pendingFile?.suggested || {}}
        fingerprint={pendingFile?.fingerprint || ''}
        filename={pendingFile?.file?.name || ''}
        onCancel={() => setPendingFile(null)}
        onConfirm={confirmMapping}
      />

      <LegacyExcelMappingDialog
        open={!!editingMapping}
        headers={editingMapping?.headers || []}
        suggested={editingMapping?.suggested || {}}
        fingerprint={editingMapping?.fingerprint || ''}
        filename="（编辑已保存的映射）"
        onCancel={() => setEditingMapping(null)}
        onConfirm={saveStoredMapping}
      />

      {mappingMgmtOpen && (
        <LegacyMappingManagerDialog
          store={mappingStore}
          files={files}
          onEdit={(fp, m) => editStoredMapping(fp, m)}
          onClose={() => setMappingMgmtOpen(false)}
        />
      )}

      {/* 用例文件详情弹窗 */}
      {selectedFileId && casesByFid[selectedFileId] && (
        <div
          style={{
            position: 'fixed', inset: 0, background: 'rgba(var(--c-shadow-rgb),0.7)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            zIndex: 100,
          }}
          onClick={() => setSelectedFileId('')}
        >
          <div
            className="card"
            style={{
              width: '90vw', maxWidth: 1200, maxHeight: '90vh', overflow: 'auto',
              margin: 0, padding: 24,
            }}
            onClick={e => e.stopPropagation()}
          >
            {/* 头部 */}
            {(() => {
              const file = files.find(f => f.file_id === selectedFileId);
              return (
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 12, marginBottom: 20 }}>
                  <span className="mi" style={{ fontSize: 24, color: 'var(--c-ok)' }}>table_chart</span>
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600, fontSize: 18, marginBottom: 4 }}>
                      {file?.name || '未知文件'}
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {casesByFid[selectedFileId].length} 条用例
                      {file?.analyzed && ` · 已分析于 ${file.analyzed_at?.slice(0, 19) || '未知'}`}
                    </div>
                  </div>
                  <button className="ghost" onClick={() => setSelectedFileId('')}>
                    <span className="mi">close</span>
                  </button>
                </div>
              );
            })()}

            {/* 解析告警 */}
            {(() => {
              const file = files.find(f => f.file_id === selectedFileId);
              if (!file?.parse_warnings?.length) return null;
              return (
                <div style={{ marginBottom: 16 }}>
                  {file.parse_warnings.map((w, i) => (
                    <div key={i} className={w.level === 'error' ? 'err' : 'muted'} style={{ fontSize: 12, marginBottom: 4 }}>
                      [{w.level}/{w.code}] {w.message}
                      {w.row != null && ` (行 ${w.row})`}
                    </div>
                  ))}
                </div>
              );
            })()}

            {/* 用例表格 */}
            <LegacyCaseTable cases={casesByFid[selectedFileId]} />
          </div>
        </div>
      )}
    </div>
  );
}


function LegacyMappingManagerDialog({ store, files, onEdit, onClose }) {
  const entries = Object.entries(store?.by_fingerprint || {});
  const stageSuffixes = store?.stage_suffixes || [];
  const extraSynonyms = store?.extra_synonyms || {};

  // 用 column_mapping_used 反查使用了该指纹映射的文件名
  function filesUsingFp(fp, mapping) {
    const headerSet = new Set(Object.keys(mapping?.header_to_standard || {}));
    return (files || [])
      .filter(f => {
        const used = Object.keys(f.column_mapping_used || {});
        if (used.length === 0) return false;
        return used.length === headerSet.size && used.every(h => headerSet.has(h));
      })
      .map(f => f.name);
  }

  return (
    <div style={{
      position: 'fixed', inset: 0, background: 'rgba(var(--c-shadow-rgb),0.6)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 90,
    }}>
      <div className="card" style={{ width: 760, maxHeight: '85vh', overflow: 'auto', margin: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 14 }}>
          <span className="mi" style={{ color: 'var(--c-primary)', fontSize: 22 }}>view_column</span>
          <div style={{ flex: 1 }}>
            <div style={{ fontWeight: 600, fontSize: 16 }}>列映射管理</div>
            <div className="muted" style={{ fontSize: 12 }}>
              查看 / 编辑该项目内已确认的列映射（按表头指纹缓存）。同指纹的后续上传会自动复用。
            </div>
          </div>
          <button className="ghost" onClick={onClose}>关闭</button>
        </div>

        {entries.length === 0 ? (
          <div className="muted" style={{ padding: 24, textAlign: 'center' }}>
            尚无任何列映射记录 — 上传一份 Excel 后会自动出现在这里。
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {entries.map(([fp, m]) => {
              const filenames = filesUsingFp(fp, m);
              const headers = Object.keys(m.header_to_standard || {});
              const mappedCount = Object.values(m.header_to_standard || {}).filter(Boolean).length;
              return (
                <div key={fp} style={{
                  border: '1px solid var(--c-border)', borderRadius: 8, padding: 12,
                  background: 'rgba(var(--c-deep-rgb),0.3)',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                    <code className="mono" style={{
                      fontSize: 11, color: 'var(--c-primary)',
                      background: 'rgba(var(--c-primary-rgb),0.08)',
                      padding: '2px 6px', borderRadius: 4,
                    }}>{fp.slice(0, 12)}</code>
                    <span className={m.confirmed ? 'tag ok' : 'tag warn'}>
                      {m.confirmed ? '已确认' : '未确认'}
                    </span>
                    <span className={m.hit_ratio >= 0.9 ? 'tag ok' : 'tag warn'}>
                      命中 {(m.hit_ratio * 100).toFixed(0)}% · {mappedCount}/{headers.length}
                    </span>
                    <button
                      className="ghost"
                      style={{ marginLeft: 'auto', padding: '4px 10px', fontSize: 12 }}
                      onClick={() => onEdit(fp, m)}
                    >
                      <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>edit</span>
                      编辑
                    </button>
                  </div>
                  {filenames.length > 0 && (
                    <div className="muted" style={{ fontSize: 11.5, marginBottom: 6 }}>
                      使用此映射的文件：{filenames.join('、')}
                    </div>
                  )}
                  <div style={{
                    display: 'grid', gridTemplateColumns: '1fr 1fr',
                    gap: '4px 12px', fontSize: 12, color: 'var(--c-text-2)',
                  }}>
                    {headers.map(h => (
                      <div key={h} style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span className="mono" style={{ color: 'var(--c-text)' }}>{h}</span>
                        <span style={{ color: m.header_to_standard[h] ? 'var(--c-ok)' : 'var(--c-text-4)' }}>
                          → {m.header_to_standard[h] || '（忽略）'}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <div style={{ marginTop: 16, paddingTop: 12, borderTop: '1px solid var(--c-border)' }}>
          <div className="muted mono" style={{
            fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', marginBottom: 8,
          }}>
            阶段后缀（用于子项拆分） · {stageSuffixes.length} 项
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {stageSuffixes.length === 0
              ? <span className="muted" style={{ fontSize: 12 }}>未配置</span>
              : stageSuffixes.map(s => (
                  <span key={s} className="tag info" style={{ fontSize: 11 }}>{s}</span>
                ))}
          </div>
          {Object.keys(extraSynonyms).length > 0 && (
            <>
              <div className="muted mono" style={{
                fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase',
                marginTop: 12, marginBottom: 8,
              }}>
                附加同义词
              </div>
              <div style={{ fontSize: 12, color: 'var(--c-text-2)' }}>
                {Object.entries(extraSynonyms).map(([std, syns]) => (
                  <div key={std} style={{ marginBottom: 4 }}>
                    <span className="mono" style={{ color: 'var(--c-text)' }}>{std}</span>
                    <span className="muted">: {(syns || []).join('、')}</span>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}


function LegacyXMindTab({ project }) {
  const [files, setFiles] = useState([]);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const [activeFid, setActiveFid] = useState('');
  const [tree, setTree] = useState(null);
  const fileInputRef = useRef(null);

  async function refresh() {
    if (!project) { setFiles([]); return; }
    try {
      const r = await api.legacyListXMind(project);
      setFiles(r.files || []);
    } catch (e) { setErr(String(e.message || e)); }
  }
  useEffect(() => { refresh(); }, [project]);

  async function upload(filesArr) {
    if (!project) { setErr('请先选择项目'); return; }
    if (!filesArr || filesArr.length === 0) return;
    setBusy(true); setErr(''); setMsg('');
    try {
      for (const f of filesArr) {
        const r = await api.legacyUploadXMind(project, f);
        if (r.already_parsed) {
          setMsg(`已存在：${f.name}`);
        } else {
          setMsg(`已解析 ${r.node_count} 节点 / ${r.leaf_count} 叶子`);
        }
      }
      setTimeout(() => setMsg(''), 2500);
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
    setBusy(false);
  }

  async function selectFile(fid) {
    if (activeFid === fid) {
      setActiveFid(''); setTree(null); return;
    }
    setActiveFid(fid); setTree(null);
    try {
      const r = await api.legacyGetXMind(project, fid);
      setTree(r.tree);
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function remove(fid, name) {
    if (!confirm(`删除 XMind "${name}"？`)) return;
    try {
      await api.legacyDeleteXMind(project, fid);
      if (activeFid === fid) { setActiveFid(''); setTree(null); }
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
  }

  return (
    <div>
      <Panel className={`folder-upload historic-upload ${drag ? 'drag' : ''}`}>
        <div className="folder-upload-inner"
          onDragOver={event => { event.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={event => { event.preventDefault(); setDrag(false); if (!busy) upload(Array.from(event.dataTransfer.files || [])); }}>
          <Glyph icon={Network} />
          <div className="folder-upload-copy"><h3>上传历史 XMind</h3><p>拖入 .xmind、.md 或 .markdown 文件，或使用文件选择。</p></div>
          <button className="ui-button ui-button-soft" type="button" disabled={busy || !project} onClick={() => fileInputRef.current?.click()}>选择文件</button>
          <input ref={fileInputRef} type="file" multiple hidden accept=".xmind,.md,.markdown"
            onChange={event => { upload(Array.from(event.target.files || [])); event.target.value = ''; }} />
        </div>
      </Panel>
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="err">{err}</p>}

      <div style={{ display: 'grid', gridTemplateColumns: '320px 1fr', gap: 12 }}>
        <div className="card ui-legacy-table" role="region" aria-label="文件与历史记录" tabIndex={0} style={{ padding: 0, margin: 0 }}>
          <div className="folder-row head" style={{ gridTemplateColumns: '1fr 70px 60px' }}>
            <div>文件名</div>
            <div>节点</div>
            <div></div>
          </div>
          {files.length === 0 && (
            <div style={{ padding: 24, textAlign: 'center' }} className="muted">暂无历史 XMind</div>
          )}
          {files.map(f => {
            const isOn = activeFid === f.file_id;
            return (
              <div
                key={f.file_id}
                className="folder-row"
                style={{
                  gridTemplateColumns: '1fr 70px 60px',
                  cursor: 'pointer',
                  background: isOn ? 'rgba(var(--c-primary-rgb),0.08)' : 'transparent',
                }}
                onClick={() => selectFile(f.file_id)}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                  <span className="mi" style={{ color: 'var(--c-warn)' }}>account_tree</span>
                  <span style={{ fontSize: 13 }}>{f.name}</span>
                  {f.analyzed && (
                    <span className="tag ok" style={{ fontSize: 11 }} title={`已分析于 ${f.analyzed_at || '未知'}`}>
                      ✓ 已分析
                    </span>
                  )}
                </div>
                <div className="mono" style={{ fontSize: 12 }}>{f.node_count ?? '-'}</div>
                <div style={{ textAlign: 'right' }}>
                  <button
                    className="danger-ghost"
                    onClick={(e) => { e.stopPropagation(); remove(f.file_id, f.name); }}
                  >删</button>
                </div>
              </div>
            );
          })}
        </div>
        <div>
          <LegacyXMindTreeView tree={tree} />
        </div>
      </div>
    </div>
  );
}

export default function Folders() {
  const [project] = useProject();
  const { state: intent } = useLocation();
  const [llm, selectedModel, setSelectedModel, defaultModel] = useScopedLLM('legacy-analysis');
  
  // 从localStorage恢复标签页状态
  const [tab, setTab] = useState(() => {
    if (['docs', 'cases', 'xmind'].includes(intent?.directoryTab)) return intent.directoryTab;
    if (['upload-documents', 'register-folder'].includes(intent?.focus)) return 'docs';
    try {
      const saved = localStorage.getItem('folders_tab');
      if (saved && ['docs', 'cases', 'xmind'].includes(saved)) {
        return saved;
      }
    } catch (e) {
      console.error('[Folders] Failed to restore tab:', e);
    }
    return 'docs';
  });

  // 保存标签页状态到localStorage
  useEffect(() => {
    try {
      localStorage.setItem('folders_tab', tab);
    } catch (e) {
      console.error('[Folders] Failed to save tab:', e);
    }
  }, [tab]);

  // 保存和恢复滚动位置
  useEffect(() => {
    const scrollKey = `folders_scroll_${tab}`;
    
    // 组件挂载时恢复滚动位置
    const savedScroll = localStorage.getItem(scrollKey);
    if (savedScroll) {
      setTimeout(() => {
        window.scrollTo(0, parseInt(savedScroll, 10));
      }, 100); // 延迟执行，等待DOM渲染
    }
    
    // 组件卸载时保存滚动位置
    return () => {
      try {
        localStorage.setItem(scrollKey, String(window.scrollY));
      } catch (e) {
        console.error('[Folders] Failed to save scroll:', e);
      }
    };
  }, [tab]);

  return (
    <div className="folder-page">
      <PageHeader title="目录管理" subtitle="维护项目的需求文档与历史资料，供知识构建和用例生成使用。" />
      <SectionNav label="资料类型" value={tab} onChange={setTab} sections={[
        { id: 'docs', label: '需求文档', icon: Folder },
        { id: 'cases', label: '历史用例', icon: Table2 },
        { id: 'xmind', label: '历史 XMind', icon: Network },
      ]} />

      {tab === 'docs' && <RequirementsTab project={project} focus={intent?.focus} />}
      {tab === 'cases' && (
        <LegacyCaseTab
          project={project}
          llm={llm}
          selectedModel={selectedModel}
          setSelectedModel={setSelectedModel}
          defaultModel={defaultModel}
        />
      )}
      {tab === 'xmind' && <LegacyXMindTab project={project} />}
    </div>
  );
}
