import React, { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import TestCaseTable from '../components/TestCaseTable.jsx';
import XMindTree from '../components/XMindTree.jsx';
import CaseEditorTable from '../components/CaseEditorTable.jsx';
import XMindTreeEditor from '../components/XMindTreeEditor.jsx';
import BatchResultCard from '../components/BatchResultCard.jsx';
import BatchUnitPreview from '../components/BatchUnitPreview.jsx';
import ErrorBoundary from '../components/ErrorBoundary.jsx';
import { useExportNameDialog } from '../components/ExportNameDialog.jsx';
import { useProject } from '../store.js';
import { BookOpen, FileSearch, FolderArchive, Layers, Network, RefreshCw } from 'lucide-react';
import { SearchField, SectionNav } from '../components/Workspace.jsx';
import EmptyState from '../components/EmptyState.jsx';
import LoadingSpinner from '../components/LoadingSpinner.jsx';
import PageHeader from '../components/PageHeader.jsx';
import DialogLayer from '../components/DialogLayer.jsx';
import { api } from '../api.js';

function formatSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '-';
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

function formatTime(ts) {
  const s = Number(ts);
  if (!Number.isFinite(s) || s <= 0) return '-';
  try { return new Date(s * 1000).toLocaleString(); } catch { return '-'; }
}

function OutputRow({ project, item, onRefresh, onPreview }) {
  const icon = item.kind === 'testcase' ? 'fact_check' : item.kind === 'xmind' ? 'account_tree' : 'picture_as_pdf';
  const iconColor = item.kind === 'testcase' ? 'var(--c-primary)' : item.kind === 'xmind' ? 'var(--c-warn)' : 'var(--c-bad-soft)';
  const typeLabel = item.kind === 'testcase' ? '测试用例' : item.kind === 'xmind' ? 'XMind' : '需求分析';
  const [requestExportName, exportDialog] = useExportNameDialog();

  function handleDownloadSource(e) {
    e.stopPropagation();
    requestExportName(item.name, async (name) => {
      const isMd = item.name.endsWith('.md');
      const data = await api.getOutputContent(project, item.kind, item.name);
      let blob;
      if (isMd && data.markdown) {
        blob = new Blob([data.markdown], { type: 'text/markdown' });
      } else {
        const payload = data.data || data;
        blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = name; a.click();
      URL.revokeObjectURL(url);
    });
  }

  function handleDownloadMarkdown(e) {
    e.stopPropagation();
    requestExportName(item.name, (name) => api.downloadOutput(project, item.kind, item.name, name));
  }

  // bug单#15：AI用例库内直接下载 .xmind（后端将 Markdown 打包为 XMind 结构）
  function handleDownloadXmind(e) {
    e.stopPropagation();
    const def = item.name.replace(/\.(md|markdown|txt)$/i, '.xmind');
    requestExportName(def, (name) => api.downloadXmind(project, item.name, name));
  }

  function handleExportExcel(e) {
    e.stopPropagation();
    const def = item.name.replace(/\.[^.]+$/, '.xlsx');
    requestExportName(def, (name) => api.exportOutputExcel(project, item.kind, item.name, name));
  }

  async function handleRename(e) {
    e.stopPropagation();
    const newName = prompt('重命名文件', item.name);
    if (newName == null || newName.trim() === item.name) return;
    if (!newName.trim()) return;
    try {
      await api.renameOutput(project, item.kind, item.name, newName.trim());
      onRefresh();
    } catch (ex) { alert(String(ex.message || ex)); }
  }

  async function handleDelete(e) {
    e.stopPropagation();
    if (!confirm(`删除 ${item.name}？`)) return;
    try {
      await api.deleteOutput(project, item.kind, item.name);
      onRefresh();
    } catch (ex) { alert(String(ex.message || ex)); }
  }

  return (
    <>
      {exportDialog}
      <div
        className="folder-row library-file-row"
        onClick={() => onPreview(item)}
      >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
        <span className="mi" aria-hidden="true" style={{ color: iconColor }}>{icon}</span>
        <span style={{ fontSize: 13, color: 'var(--c-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          <button className="ui-title-button knowledge-file-name" type="button" title={item.name}>{item.name}</button>
        </span>
      </div>
      <div className="library-row-size">{formatSize(item.size)}</div>
      <div className="library-row-time">{formatTime(item.mtime)}</div>
      <div>
        <span className="tag info mono">
          {typeLabel}
        </span>
      </div>
      <div className="library-row-actions">
        {item.kind === 'testcase' && (
          <>
            <button className="icon-btn" onClick={handleDownloadSource} title={item.name.endsWith('.md') ? '下载 MD' : '下载 JSON'}>
              <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>{item.name.endsWith('.md') ? 'description' : 'data_object'}</span>
            </button>
            <button className="icon-btn" onClick={handleExportExcel} title="导出 Excel">
              <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>grid_on</span>
            </button>
          </>
        )}
        {item.kind === 'xmind' && (
          <>
            <button className="icon-btn" onClick={handleDownloadXmind} title="导出 XMind（.xmind）">
              <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>account_tree</span>
            </button>
            <button className="icon-btn" onClick={handleDownloadMarkdown} title="导出 Markdown">
              <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>download</span>
            </button>
          </>
        )}
        {item.kind === 'req_analysis' && (
          <button className="icon-btn" onClick={handleDownloadMarkdown} title="下载 PDF">
            <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>download</span>
          </button>
        )}
        <button className="icon-btn" onClick={handleRename} title="重命名">
          <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>edit</span>
        </button>
        <button className="icon-btn" onClick={handleDelete} title="删除" style={{ color: 'var(--c-bad-soft)' }}>
          <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>close</span>
        </button>
      </div>
      </div>
    </>
  );
}

export default function Results({ workbenchFilter }) {
  const [project] = useProject();
  const location = useLocation();
  const [items, setItems] = useState([]);
  const [batches, setBatches] = useState([]);
  const [err, setErr] = useState('');
  const [pageFilter, setFilter] = useState(['testcase', 'xmind', 'req_analysis', 'batch'].includes(location.state?.outputFilter) ? location.state.outputFilter : 'all');
  const filter = workbenchFilter || pageFilter;
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const request = useRef(0);
  const previewRequest = useRef(0);
  const previewOpener = useRef(null);
  const closePreviewButton = useRef(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(workbenchFilter ? 5 : 10);
  const [previewItem, setPreviewItem] = useState(null);
  const [previewContent, setPreviewContent] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewErr, setPreviewErr] = useState('');
  const [openBatch, setOpenBatch] = useState(null);  // full manifest of the opened batch folder
  // 导出命名弹窗（bug单#3）：预览弹窗内的下载按钮
  const [requestExportName, exportDialog] = useExportNameDialog();
  const [batchPreview, setBatchPreview] = useState(null);  // {name, content, kind}
  // 在线编辑（bug单#16）：单文件预览弹窗的编辑草稿与另存状态
  const [editing, setEditing] = useState(false);
  const [draftCases, setDraftCases] = useState([]);
  const [draftMd, setDraftMd] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const navigate = useNavigate();

  async function refresh() {
    const revision = ++request.current;
    if (!project) { setItems([]); setBatches([]); setLoading(false); return; }
    setErr('');
    setLoading(true);
    try {
      const [files, batch] = await Promise.all([
        workbenchFilter === 'batch' ? null : api.listOutputs(project, workbenchFilter),
        workbenchFilter === 'batch' ? api.batchList(project) : workbenchFilter ? null : api.batchList(project).catch(() => ({ batches: [] })),
      ]);
      if (request.current !== revision) return;
      setItems(files?.outputs || []);
      setBatches(batch?.batches || []);
    } catch (e) {
      if (request.current === revision) setErr(String(e.message || e));
    } finally {
      if (request.current === revision) setLoading(false);
    }
  }

  useEffect(() => { refresh(); return () => { request.current++; }; }, [project, workbenchFilter]);
  useEffect(() => { setPage(1); }, [filter, project, pageSize, search]);
  useEffect(() => { if (workbenchFilter && previewItem) closePreviewButton.current?.focus(); }, [previewItem, workbenchFilter]);

  // Auto-open preview when ?kind=&name= present in URL
  useEffect(() => {
    if (workbenchFilter || !project || items.length === 0) return;
    const params = new URLSearchParams(location.search);
    const kind = params.get('kind');
    const name = params.get('name');
    if (!kind || !name) return;
    const target = items.find(it => it.kind === kind && it.name === name);
    if (target) {
      setFilter(kind);
      openPreview(target);
      navigate('/results', { replace: true });
    }
  }, [items, project, location.search]);

  async function openPreview(item) {
    const revision = ++previewRequest.current;
    if (workbenchFilter && !previewItem) previewOpener.current = document.activeElement;
    setPreviewItem(item);
    setPreviewContent(null);
    setPreviewErr('');
    setPreviewLoading(true);
    setEditing(false);
    try {
      const r = await api.getOutputContent(project, item.kind, item.name);
      if (revision === previewRequest.current) setPreviewContent(r);
    } catch (e) {
      if (revision === previewRequest.current) setPreviewErr(String(e.message || e));
    } finally {
      if (revision === previewRequest.current) setPreviewLoading(false);
    }
  }

  function closePreview() {
    previewRequest.current++;
    if (workbenchFilter) requestAnimationFrame(() => previewOpener.current?.focus());
    setPreviewItem(null);
    setPreviewContent(null);
    setPreviewErr('');
    setEditing(false);
  }

  // ---- 在线编辑（bug单#16）：编辑 → 另存为新文件，原文件不动 ----------------

  const canEdit = (previewItem?.kind === 'testcase' || previewItem?.kind === 'xmind')
    && !!previewContent && !previewContent.truncated;

  function startEdit() {
    if (!previewItem || !previewContent) return;
    if (previewItem.kind === 'testcase') {
      setDraftCases(structuredClone(previewContent.cases || previewContent.data?.cases || []));
    } else {
      setDraftMd(String(previewContent.markdown || ''));
    }
    setEditing(true);
  }

  function saveEditedAsNew() {
    if (!previewItem) return;
    const kind = previewItem.kind;
    const srcName = previewItem.name;
    const stem = srcName.replace(/\.[^.]+$/, '');
    const ext = kind === 'xmind' ? '.md' : (srcName.endsWith('.md') || srcName.endsWith('.json') ? srcName.slice(srcName.lastIndexOf('.')) : '.json');
    // testcase .md 的标题取原文档一级标题，保持另存后文档结构一致
    let title = null;
    if (kind === 'testcase' && previewContent?.markdown) {
      const m = String(previewContent.markdown).match(/^#\s+(.+)$/m);
      if (m) title = m[1].trim();
    }
    const payload = kind === 'xmind'
      ? { markdown: draftMd }
      : {
        cases: draftCases,
        document: previewItem.name.endsWith('.json') ? (previewContent?.data ?? undefined) : undefined,
        title,
      };
    requestExportName(`${stem}_编辑版${ext}`, async (newName) => {
      setSavingEdit(true);
      try {
        await api.saveOutputAs(project, kind, srcName, newName, payload);
        setEditing(false);
        await refresh();
        // 直接打开新文件预览
        openPreview({ kind, name: newName, size: 0, mtime: Date.now() / 1000 });
      } finally {
        setSavingEdit(false);
      }
    }, null, {
      title: '另存为新文件',
      desc: `编辑结果将另存为新文件「${stem}」，原文件保持不变`,
      confirmLabel: '保存',
      confirmIcon: 'save',
      errorPrefix: '保存失败：',
      icon: 'save',
    });
  }

  const matches = value => String(value || '').toLowerCase().includes(search.trim().toLowerCase());
  const filtered = items.filter(item => (filter === 'all' || item.kind === filter) && matches(item.name));
  const matchingBatches = batches.filter(batch => matches(batch.batch_name));
  const tcCount = items.filter(i => i.kind === 'testcase').length;
  const xmCount = items.filter(i => i.kind === 'xmind').length;
  const reqCount = items.filter(i => i.kind === 'req_analysis').length;
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const pageStart = filtered.length === 0 ? 0 : (currentPage - 1) * pageSize + 1;
  const pageEnd = Math.min(currentPage * pageSize, filtered.length);
  const paged = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  const previewPanel = previewItem && (
    <section className={workbenchFilter ? 'knowledge-preview' : 'library-preview'} aria-label={workbenchFilter ? '产出预览' : undefined}>
      <header className="library-preview-heading">
        <div className="library-preview-title">
          <span className="mi" aria-hidden="true" style={{ color: previewItem.kind === 'testcase' ? 'var(--c-primary)' : previewItem.kind === 'xmind' ? 'var(--c-warn)' : 'var(--c-bad-soft)' }}>
            {previewItem.kind === 'testcase' ? 'fact_check' : previewItem.kind === 'xmind' ? 'account_tree' : 'picture_as_pdf'}
          </span>
          <h2 title={previewItem.name}>{previewItem.name}</h2>
        </div>
        <div className="ui-actions library-preview-actions">
          {canEdit && !editing && (
            <button
              className="ghost"
              style={{ padding: '4px 12px', fontSize: 12 }}
              onClick={startEdit}
              title="在线编辑（另存为新文件）"
            >
              <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>edit</span>
              编辑
            </button>
          )}
          {editing && (
            <>
              <button className="ghost" style={{ padding: '4px 12px', fontSize: 12 }} onClick={() => setEditing(false)}>
                取消编辑
              </button>
              <button className="primary" style={{ padding: '4px 12px', fontSize: 12 }} disabled={savingEdit} onClick={saveEditedAsNew}>
                <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>save</span>
                {savingEdit ? '保存中…' : '另存为新文件'}
              </button>
            </>
          )}
          {previewItem.kind === 'xmind' && !editing && (
            <button
              className="primary"
              style={{ padding: '4px 12px', fontSize: 12 }}
              onClick={() => {
                const def = previewItem.name.replace(/\.(md|markdown|txt)$/i, '.xmind');
                requestExportName(def, (name) => api.downloadXmind(project, previewItem.name, name));
              }}
            >
              <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>account_tree</span>
              下载 XMind
            </button>
          )}
          <button ref={closePreviewButton} data-dialog-focus className="icon-btn" aria-label="关闭预览" onClick={closePreview} title="关闭预览">
            <span className="mi" aria-hidden="true">close</span>
          </button>
        </div>
      </header>
      {editing && (
        <div className="muted" style={{ padding: '8px 20px 0', fontSize: 12 }}>
          编辑不会改动原文件；点击「另存为新文件」后编辑结果进入 AI 用例库
        </div>
      )}
      <div className="library-preview-body">
        <ErrorBoundary>
        {previewLoading && <p className="muted">加载中…</p>}
        {previewErr && <p className="err">{previewErr}</p>}
        {previewContent && !previewLoading && (
          <>
            {previewItem.kind === 'testcase' && !editing && (
              <TestCaseTable className="library-case-table" cases={previewContent.cases || previewContent.data?.cases || []} />
            )}
            {previewItem.kind === 'testcase' && editing && (
              <CaseEditorTable cases={draftCases} onChange={setDraftCases} />
            )}
            {previewItem.kind === 'xmind' && !editing && (
              <XMindTree markdown={previewContent.markdown || ''} />
            )}
            {previewItem.kind === 'xmind' && editing && (
              <XMindTreeEditor markdown={draftMd} onChange={setDraftMd} />
            )}
            {previewItem.kind === 'req_analysis' && (
              <div style={{ textAlign: 'center', padding: 32 }}>
                <span className="mi" style={{ fontSize: 42, color: 'var(--c-bad-soft)' }}>picture_as_pdf</span>
                <h3 style={{ marginTop: 12, marginBottom: 8 }}>需求分析 PDF</h3>
                <p className="muted" style={{ margin: 0 }}>
                  {formatSize(previewContent.size)} · {formatTime(previewContent.mtime)}
                </p>
                <button
                  className="primary"
                  style={{ marginTop: 16 }}
                  onClick={() => requestExportName(previewItem.name, (name) => api.downloadOutput(project, 'req_analysis', previewItem.name, name))}
                >
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>download</span>
                  下载 PDF
                </button>
              </div>
            )}
            {previewContent.truncated && (
              <p className="muted" style={{ marginTop: 8 }}>
                <span className="tag warn">已截断</span>
                文件过大，仅显示前 40000 字符{previewItem.kind !== 'req_analysis' ? '，不支持在线编辑' : ''}。
              </p>
            )}
          </>
        )}
        </ErrorBoundary>
      </div>
      {exportDialog}
    </section>
  );

  return (
    <div className={workbenchFilter ? 'results-workbench' : 'results-page'}>
      {!workbenchFilter && <>
        <PageHeader title="AI 用例库" subtitle="浏览、预览和导出项目生成的用例、思维导图与需求分析。" />
        <SectionNav label="产出分类" value={filter} onChange={next => { setFilter(next); setOpenBatch(null); }} sections={[
          { id: 'all', label: '全部', icon: Layers, count: items.length },
          { id: 'testcase', label: '测试用例', icon: BookOpen, count: tcCount },
          { id: 'xmind', label: 'XMind', icon: Network, count: xmCount },
          { id: 'req_analysis', label: '需求分析', icon: FileSearch, count: reqCount },
          { id: 'batch', label: '批次文件夹', icon: FolderArchive, count: batches.length },
        ]} />
      </>}

      {!openBatch && <div hidden={Boolean(workbenchFilter && previewItem)} className="knowledge-results-toolbar library-toolbar">
        <SearchField value={search} onChange={setSearch} placeholder={filter === 'batch' ? '按批次名称查找…' : '按文件名查找…'} />
        <span className="ui-note library-result-count" role="status">{!loading && !err && (filter === 'batch' ? matchingBatches.length + ' 个批次' : filtered.length + ' 个文件')}</span>
        <button type="button" className="ui-button" disabled={loading || !project} onClick={refresh}><RefreshCw size={15} aria-hidden="true" />刷新</button>
      </div>}
      {err && <p className="ui-notice ui-notice-error" role="alert">{err}</p>}

      <div hidden={Boolean(workbenchFilter && previewItem)}>
      {loading || err ? (loading && <div className="ui-panel"><LoadingSpinner message="正在读取项目产出…" /></div>) : filter === 'batch' ? (
        openBatch ? (
          <div className="card library-open-batch" style={{ padding: 16 }}>
            <div className="row" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
              <button className="ghost" onClick={() => setOpenBatch(null)} style={{ padding: '4px 12px', fontSize: 12 }}>
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>arrow_back</span>
                返回批次列表
              </button>
              <button
                className="ghost"
                style={{ color: 'var(--c-bad-soft)', padding: '4px 12px', fontSize: 12 }}
                onClick={async () => {
                  if (!confirm(`删除批次「${openBatch.batch_name}」及其所有文件？`)) return;
                  try {
                    await api.batchDelete(project, openBatch.batch_id);
                    setOpenBatch(null);
                    refresh();
                  } catch (e) { alert(String(e.message || e)); }
                }}
              >
                <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>delete</span>
                删除整个批次
              </button>
            </div>
            <BatchResultCard
              manifest={openBatch}
              onDownload={(fmt) => {
                const fname = fmt === 'zip'
                  ? `${openBatch.batch_name}.zip`
                  : fmt === 'xmind'
                    ? `${openBatch.batch_name}.xmind`
                    : (openBatch.kind === 'testcase' ? `${openBatch.batch_name}.xlsx` : `${openBatch.batch_name}.md`);
                requestExportName(fname, async (name) => {
                  try { await api.batchDownload(project, openBatch.batch_id, fmt, name); }
                  catch (e) { alert(String(e.message || e)); }
                });
              }}
              onPreviewUnit={async (unit) => {
                try {
                  const r = await api.batchGetUnit(project, openBatch.batch_id, unit.unit_id);
                  if (r.missing) { alert('该模块文件不存在'); return; }
                  setBatchPreview({
                    name: unit.output_file || `${unit.unit_id}`,
                    content: r.content || '',
                    kind: openBatch.kind,
                  });
                } catch (e) { alert(String(e.message || e)); }
              }}
            />
          </div>
        ) : matchingBatches.length === 0 ? (
          <div className="ui-panel library-empty"><EmptyState
            icon="folder_open" message={search.trim() ? '没有匹配的批次。' : '暂无批次。可在 AI 对话中按模块生成用例或思维导图。'} /></div>
        ) : (
          <div className="card ui-legacy-table library-table library-batch-table" role="region" aria-label="批次文件夹" tabIndex={0}>
            <div className="folder-row head library-batch-row">
              <div>批次名</div>
              <div>类型</div>
              <div>模块</div>
              <div>状态</div>
              <div>更新</div>
              <div></div>
            </div>
            {matchingBatches.map(b => (
              <div
                key={b.batch_id}
                className="folder-row library-batch-row"
                onClick={async () => {
                  try {
                    const m = await api.batchGet(project, b.batch_id);
                    setOpenBatch(m);
                  } catch (e) { alert(String(e.message || e)); }
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <span className="mi" style={{ color: 'var(--c-primary)' }}>folder</span>
                  <span style={{ fontSize: 13, color: 'var(--c-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    <button type="button" className="ui-title-button" title={b.batch_name}>{b.batch_name}</button>
                  </span>
                </div>
                <div>
                  <span className="tag info mono">{b.kind === 'testcase' ? '测试用例' : 'XMind'}</span>
                </div>
                <div style={{ color: 'var(--c-text-2)', fontSize: 12.5 }}>
                  {b.done_count}/{b.unit_count} 个模块
                </div>
                <div style={{ fontSize: 12.5, color: b.status === 'done' ? 'var(--c-ok)' : b.status === 'failed' ? 'var(--c-bad-strong)' : 'var(--c-primary)' }}>
                  {{ draft: '草稿', running: '运行中', done: '完成', partial: '部分完成', failed: '失败' }[b.status] || b.status}
                </div>
                <div style={{ color: 'var(--c-text-3)', fontSize: 12 }}>
                  {b.updated_at ? new Date(b.updated_at).toLocaleString() : '-'}
                </div>
                <div className="library-row-actions">
                  {b.kind === 'xmind' && (
                    <button
                      className="icon-btn"
                      title="下载 XMind（.xmind）"
                      onClick={(e) => {
                        e.stopPropagation();
                        requestExportName(`${b.batch_name}.xmind`, async (name) => {
                          try { await api.batchDownload(project, b.batch_id, 'xmind', name); }
                          catch (ex) { alert(String(ex.message || ex)); }
                        });
                      }}
                    >
                      <span className="mi" style={{ fontSize: 14 }}>account_tree</span>
                    </button>
                  )}
                  <button
                    className="icon-btn"
                    title={b.kind === 'testcase' ? '下载合并 Excel' : '下载合并 MD'}
                    onClick={(e) => {
                      e.stopPropagation();
                      const fname = b.kind === 'testcase' ? `${b.batch_name}.xlsx` : `${b.batch_name}.md`;
                      requestExportName(fname, async (name) => {
                        try { await api.batchDownload(project, b.batch_id, 'merged', name); }
                        catch (ex) { alert(String(ex.message || ex)); }
                      });
                    }}
                  >
                    <span className="mi" style={{ fontSize: 14 }}>{b.kind === 'testcase' ? 'grid_on' : 'description'}</span>
                  </button>
                  <button
                    className="icon-btn"
                    title="下载 zip"
                    onClick={(e) => {
                      e.stopPropagation();
                      requestExportName(`${b.batch_name}.zip`, async (name) => {
                        try { await api.batchDownload(project, b.batch_id, 'zip', name); }
                        catch (ex) { alert(String(ex.message || ex)); }
                      });
                    }}
                  >
                    <span className="mi" aria-hidden="true" style={{ fontSize: 14 }}>archive</span>
                  </button>
                  <button
                    className="icon-btn"
                    title="删除批次"
                    style={{ color: 'var(--c-bad-soft)' }}
                    onClick={async (e) => {
                      e.stopPropagation();
                      if (!confirm(`删除批次 ${b.batch_name}？`)) return;
                      try { await api.batchDelete(project, b.batch_id); refresh(); }
                      catch (ex) { alert(String(ex.message || ex)); }
                    }}
                  >
                    <span className="mi" style={{ fontSize: 14 }}>close</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        )
      ) : filtered.length === 0 ? (
        <div className="ui-panel library-empty"><EmptyState icon="inbox" message={
          !project ? '请选择要浏览用例的项目。'
            : search.trim() ? '没有匹配的文件。'
            : items.length === 0 ? '暂无产出。可从 AI 对话生成测试用例或思维导图。'
            : '该分类暂无产出。'} /></div>
      ) : (
        <div className="card ui-legacy-table knowledge-file-table library-table" role="region" aria-label="生成文件" tabIndex={0}>
          <div className="folder-row head library-file-row">
            <div>文件名</div>
            <div>大小</div>
            <div>生成时间</div>
            <div>类型</div>
            <div></div>
          </div>
          {paged.map(item => (
            <OutputRow
              key={`${item.kind}/${item.name}`}
              project={project}
              item={item}
              onRefresh={refresh}
              onPreview={openPreview}
            />
          ))}
          <div className="knowledge-file-pagination" style={{
            padding: '10px 16px', borderTop: '1px solid var(--c-border-soft)',
            color: 'var(--c-text-4)', fontSize: 12, fontFamily: '"Space Grotesk", monospace',
            display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap',
          }}>
            <span>
              显示 {pageStart}–{pageEnd} / {filtered.length} 个文件
            </span>
            <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span>每页</span>
              <select
                aria-label="每页文件数"
                value={pageSize}
                onChange={e => setPageSize(Number(e.target.value))}
                style={{ width: 72 }}
              >
                {(workbenchFilter ? [5, 10, 20] : [10, 20, 50]).map(n => <option key={n} value={n}>{n}</option>)}
              </select>
              <button className="ghost" disabled={currentPage <= 1} onClick={() => setPage(p => Math.max(1, p - 1))}>
                上一页
              </button>
              <span>{currentPage} / {totalPages}</span>
              <button className="ghost" disabled={currentPage >= totalPages} onClick={() => setPage(p => Math.min(totalPages, p + 1))}>
                下一页
              </button>
            </span>
          </div>
        </div>
      )}

      </div>

      {batchPreview && (
        <BatchUnitPreview
          project={project}
          name={batchPreview.name}
          kind={batchPreview.kind}
          content={batchPreview.content}
          onClose={() => setBatchPreview(null)}
          onSaved={() => refresh()}
        />
      )}

      {previewPanel && (workbenchFilter ? previewPanel : (
        <DialogLayer label="产出预览" onDismiss={editing ? undefined : closePreview}>{previewPanel}</DialogLayer>
      ))}
      {!previewItem && exportDialog}
    </div>
  );
}
