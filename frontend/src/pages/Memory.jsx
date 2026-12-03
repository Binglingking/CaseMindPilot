import React, { useEffect, useState, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import useWorkbenchFocus from '../workbench/useWorkbenchFocus.js';
import { AlignLeft, BookOpen, Clock3, FileCode2, History, List, ShieldCheck, Wrench } from 'lucide-react';
import PageHeader from '../components/PageHeader.jsx';
import EmptyState from '../components/EmptyState.jsx';
import { PanelHeading, SectionNav } from '../components/Workspace.jsx';
import { api } from '../api.js';
import { useProject } from '../store.js';
import InferredReviewPanel from '../components/InferredReviewPanel.jsx';
import useInferredReview from '../hooks/useInferredReview.js';
import AiModelSelect, { useScopedLLM } from '../components/AiModelSelect.jsx';

const LS_LAST_BUILD = (project) => `casemind.lastBuild.${project}`;
const LS_BUILD_BUSY = (project) => `casemind.buildBusy.${project}`;
const COOLDOWN_MS = 5000; // 构建冷却时间（5秒）

function getLastBuild(project) {
  try { return JSON.parse(localStorage.getItem(LS_LAST_BUILD(project)) || 'null'); }
  catch { return null; }
}
function setLastBuild(project, data) {
  if (data) localStorage.setItem(LS_LAST_BUILD(project), JSON.stringify(data));
  else localStorage.removeItem(LS_LAST_BUILD(project));
}
function getBuildBusy(project) {
  return localStorage.getItem(LS_BUILD_BUSY(project)) === '1';
}
function setBuildBusy(project, v) {
  if (v) localStorage.setItem(LS_BUILD_BUSY(project), '1');
  else localStorage.removeItem(LS_BUILD_BUSY(project));
}
function formatTimeStr(iso) {
  if (!iso) return '-';
  try { return new Date(iso).toLocaleString(); } catch { return iso; }
}
function elapsed(started, finished) {
  if (!started || !finished) return '-';
  const ms = new Date(finished) - new Date(started);
  if (ms < 1000) return `${ms}ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = s / 60;
  return `${m.toFixed(1)}min`;
}
function isBuildCooldown(project) {
  const lb = getLastBuild(project);
  if (!lb?.finishedAt) return false;
  return (Date.now() - new Date(lb.finishedAt).getTime()) < COOLDOWN_MS;
}

function Stat({ label, value, icon, tone }) {
  const color = {
    add: 'var(--c-ok)', upd: 'var(--c-warn)', skip: 'var(--c-text-2)', del: 'var(--c-bad-soft)',
  }[tone] || 'var(--c-primary)';
  return (
    <div className="stat-card">
      <div className="stat-label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <span className="mi" style={{ fontSize: 14, color }}>{icon}</span>
        {label}
      </div>
      <div className="stat-value" style={{ color }}>{value}</div>
    </div>
  );
}

export default function Memory({ workbenchView, visible = true }) {
  const [project] = useProject();
  const { state: intent } = useLocation();
  const buildOptions = useRef(null);
  useWorkbenchFocus(buildOptions, intent?.focus === 'memory-build');
  const [llm, selectedModel, setSelectedModel, defaultModel] = useScopedLLM('memory-build');
  const [memory, setMemory] = useState('');
  const [prompt, setPrompt] = useState('');
  const [log, setLog] = useState([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [rebuildAll, setRebuildAll] = useState(false);
  const [incremental, setIncremental] = useState(true);
  const [editingMem, setEditingMem] = useState(false);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [result, setResult] = useState(null);
  const [pageTab, setTab] = useState(['versions', 'builds'].includes(intent?.memoryTab) ? intent.memoryTab : 'memory');
  const tab = workbenchView || pageTab;
  const showBuild = !workbenchView || tab === 'build';
  const [reading, setReading] = useState(false);
  const [readRevision, reloadRead] = useState(0);
  const [memoryLoaded, setMemoryLoaded] = useState(false);
  const [versions, setVersions] = useState([]);
  const [builds, setBuilds] = useState([]);
  const [previewVersion, setPreviewVersion] = useState(null);
  const [previewBuild, setPreviewBuild] = useState(null);

  const inferredReview = useInferredReview(workbenchView ? '' : project);
  
  // Memory build progress tracking
  const [buildProgress, setBuildProgress] = useState(null);
  const [checkingBuild, setCheckingBuild] = useState(false);
  const currentView = useRef(null);
  currentView.current = { workbenchView, visible, editingMem };
  const progressPollRef = useRef(null);

  async function refresh() {
    setErr('');
    if (!project) return;
    try {
      const r = await api.getMemory(project);
      setMemory(r.memory_md || '');
      setMemoryLoaded(true);
      setPrompt(r.memory_prompt || '');
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function refreshVersions() {
    if (!project) { setVersions([]); return; }
    try {
      const r = await api.listVersions(project);
      setVersions(r.versions || []);
    } catch (error) { setVersions([]); setErr(error.message || String(error)); }
  }

  async function refreshBuilds() {
    if (!project) { setBuilds([]); return; }
    try {
      const r = await api.listBuilds(project);
      setBuilds(r.builds || []);
    } catch (error) { setBuilds([]); setErr(error.message || String(error)); }
  }

  useEffect(() => {
    if (!visible) return;
    let current = true;
    setErr('');
    const requests = [];
    if (!workbenchView || (workbenchView === 'memory' && !editingMem)) requests.push(refresh());
    if (!workbenchView || workbenchView === 'versions') requests.push(refreshVersions());
    if (!workbenchView || workbenchView === 'builds') requests.push(refreshBuilds());
    setReading(Boolean(requests.length));
    Promise.all(requests).finally(() => { if (current) setReading(false); });
    return () => { current = false; };
  }, [project, workbenchView, visible, readRevision]);

  const lastBuild = getLastBuild(project);
  const wasBuilding = getBuildBusy(project);
  const cooldownEnds = Date.parse(lastBuild?.finishedAt || '') + COOLDOWN_MS;
  const [, tick] = useState(0);
  const cooldown = cooldownEnds > Date.now();
  useEffect(() => {
    if (!cooldown) return;
    const timeout = setTimeout(() => tick(value => value + 1), Math.max(0, cooldownEnds - Date.now()) + 1);
    return () => clearTimeout(timeout);
  }, [cooldownEnds, cooldown]);

  async function refreshAfterBuild() {
    const view = currentView.current;
    if (!view.visible) return;
    const reads = [];
    if ((!view.workbenchView || view.workbenchView === 'memory') && !view.editingMem) reads.push(refresh());
    if (!view.workbenchView || view.workbenchView === 'versions') reads.push(refreshVersions());
    if (!view.workbenchView || view.workbenchView === 'builds') reads.push(refreshBuilds());
    await Promise.all(reads);
  }

  useEffect(() => {
    if (!project || !visible || !showBuild || progressPollRef.current) return;
    let current = true;
    setCheckingBuild(true);
    api.getMemoryBuildProgress(project).then(progress => {
      if (!current) return;
      if (['running', 'paused'].includes(progress.status)) {
        setBuildProgress(progress);
        setBusy(true);
        startProgressPolling();
      } else {
        setBuildBusy(project, false);
      }
    }).catch(error => { if (current) setErr(String(error.message || error)); })
      .finally(() => { if (current) setCheckingBuild(false); });
    return () => { current = false; };
  }, [project, visible, showBuild]);

  async function build() {
    if (!project) { setErr('请先选择项目'); return; }
    if (!llm.api_key) { setErr('请先在「设置」填写 API Key'); return; }
    if (isBuildCooldown(project)) { setErr('构建冷却中，请稍后再试'); return; }
    
    setBusy(true); 
    setMsg(''); 
    setErr(''); 
    setLog([]); 
    setResult(null);
    setBuildProgress(null); // 重置进度
    setBuildBusy(project, true);
    
    try {
      // 启动后台构建（异步）
      const buildPromise = api.buildMemory(project, llm, {
        rebuild_all: rebuildAll,
        incremental: incremental && !rebuildAll,
      });
      
      // 立即开始轮询进度
      startProgressPolling();
      
      // 等待构建完成
      const r = await buildPromise;
      
      // 构建完成后的处理（由轮询器处理，这里只是兜底）
      if (!buildProgress || buildProgress.status !== 'completed') {
        setResult(r);
        setLog(r.log || []);
        const buildMsg = (
          `已完成：新增 ${r.added?.length || 0} · 更新 ${r.updated?.length || 0}` +
          ` · 跳过 ${r.skipped?.length || 0} · 删除 ${r.removed?.length || 0}`
        );
        setMsg(buildMsg);
        setLastBuild(project, {
          finishedAt: new Date().toISOString(),
          summary: buildMsg,
          added: r.added?.length || 0,
          updated: r.updated?.length || 0,
          skipped: r.skipped?.length || 0,
          removed: r.removed?.length || 0,
          type: rebuildAll ? 'full' : 'incremental',
        });
        await refreshAfterBuild();
        setBusy(false);
        setBuildBusy(project, false);
        stopProgressPolling();
      }
    } catch (e) { 
      setErr(String(e.message || e)); 
      setBusy(false);
      setBuildBusy(project, false);
      stopProgressPolling();
    }
  }

  // 开始轮询进度
  function startProgressPolling() {
    if (progressPollRef.current) return; // 已经在轮询
    

    
    const poll = async () => {
      try {
        const progress = await api.getMemoryBuildProgress(project);
        setBuildProgress(progress);
        
        // 如果构建完成/取消/错误，停止轮询
        if (['completed', 'cancelled', 'error'].includes(progress.status)) {
          stopProgressPolling();
          
          // 刷新页面数据
          await refreshAfterBuild();
          
          // 显示完成消息
          if (progress.status === 'completed') {
            setMsg(`构建完成！耗时 ${formatSeconds(progress.elapsed_seconds)}`);
          } else if (progress.status === 'cancelled') {
            setMsg('构建已取消，已有记忆已保留');
          } else if (progress.status === 'error') {
            setErr(`构建失败: ${progress.error || '未知错误'}`);
          }
          
          setBusy(false);
          setBuildBusy(project, false);
        }
      } catch (e) {
        console.error('Failed to fetch progress:', e);
      }
    };
    
    // 立即执行一次
    poll();
    
    // 每2秒轮询一次
    progressPollRef.current = setInterval(poll, 2000);
  }

  // 停止轮询进度
  function stopProgressPolling() {
    if (progressPollRef.current) {
      clearInterval(progressPollRef.current);
      progressPollRef.current = null;
    }

  }

  // 暂停构建
  async function pauseBuild() {
    try {
      await api.pauseMemoryBuild(project);
      setMsg('暂停请求已发送，将在当前文件处理完成后暂停');
    } catch (e) {
      setErr(String(e.message || e));
    }
  }

  // 继续构建
  async function resumeBuild() {
    try {
      await api.resumeMemoryBuild(project);
      setMsg('继续构建');
    } catch (e) {
      setErr(String(e.message || e));
    }
  }

  // 取消构建
  async function cancelBuild() {
    if (!confirm('确定要取消构建吗？\n\n已生成的 memory.md 和 prompt 将保留。\n未完成的处理将停止。')) {
      return;
    }
    
    try {
      await api.cancelMemoryBuild(project);
      setMsg('取消请求已发送');
      stopProgressPolling();
      setBusy(false);
      setBuildBusy(project, false);
    } catch (e) {
      setErr(String(e.message || e));
    }
  }

  // 格式化秒数为 mm:ss
  function formatSeconds(seconds) {
    if (!seconds && seconds !== 0) return '0:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  }

  // 清理轮询器（组件卸载时）
  useEffect(() => {
    return () => {
      stopProgressPolling();
    };
  }, []);

  async function saveMem() {
    try {
      await api.saveMemory(project, memory, true);
      setEditingMem(false);
      setMsg('memory.md 已保存，prompt 已同步重建（新版本已记录）');
      setLastBuild(project, {
        ...getLastBuild(project),
        editedAt: new Date().toISOString(),
      });
      await refresh();
      await refreshVersions();
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function restoreFromBuild(buildId) {
    if (!confirm(`恢复到构建 #${buildId} 时的记忆状态？当前 memory.md 将被替换。`)) return;
    try {
      await api.restoreFromBuild(project, buildId);
      setMsg(`已恢复到构建 #${buildId}`);
      await refresh();
      await refreshVersions();
      await refreshBuilds();
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function savePrompt() {
    try {
      await api.savePrompt(project, prompt);
      setEditingPrompt(false);
      setMsg('memory_prompt.txt 已保存');
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function viewVersion(vId) {
    if (previewVersion?.id === vId) { setPreviewVersion(null); return; }
    try {
      const r = await api.getVersion(project, vId);
      setPreviewVersion(r);
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function restoreVersion(vId) {
    if (!confirm(`恢复到版本 ${vId}？当前 memory.md 将被替换。`)) return;
    try {
      await api.restoreVersion(project, vId);
      setMsg(`已恢复到 ${vId}`);
      await refresh();
      await refreshVersions();
    } catch (e) { setErr(String(e.message || e)); }
  }

  async function viewBuild(bId) {
    if (previewBuild?.id === bId) { setPreviewBuild(null); return; }
    try {
      const r = await api.getBuild(project, bId);
      setPreviewBuild({ id: bId, ...r });
    } catch (e) { setErr(String(e.message || e)); }
  }

  const resultStats = result ? {
    added: (result.added || []).length,
    updated: (result.updated || []).length,
    skipped: (result.skipped || []).length,
    removed: (result.removed || []).length,
  } : null;

  return (
    <div className={workbenchView ? undefined : 'memory-page'}>
      {!workbenchView && <PageHeader title="记忆面板" subtitle="阅读项目知识，管理构建与版本记录。"
        actions={<button type="button" className="ui-button memory-jump" onClick={() => {
          buildOptions.current?.focus({ preventScroll: true });
          buildOptions.current?.scrollIntoView({ block: 'start' });
        }}><Wrench size={16} aria-hidden="true" />构建选项</button>} />}

      {wasBuilding && lastBuild && !busy && (
        <div className="card" style={{
          borderColor: 'rgba(var(--c-warn-rgb),0.3)',
          background: 'rgba(var(--c-warn-rgb),0.05)',
          marginBottom: 16,
        }}>
          <span className="mi" style={{ color: 'var(--c-warn)', verticalAlign: -2, marginRight: 6 }}>warning</span>
          <span style={{ color: 'var(--c-text)', fontSize: 13 }}>
            检测到上次构建可能未完成（{formatTimeStr(lastBuild.finishedAt)}）。
            如需恢复，可在「版本历史」中查看最近的版本。
          </span>
        </div>
      )}
      {msg && <p className="ok" style={{ marginLeft: 4 }}>{msg}</p>}
      {err && <div className="ui-notice ui-notice-error" role="alert">{err}
        {workbenchView && tab !== 'build' && !editingMem && <button className="btn-sm" type="button" onClick={() => reloadRead(n => n + 1)}>重新读取</button>}
      </div>}

      {!workbenchView && <SectionNav label="记忆资料" value={tab} onChange={next => {
        setTab(next);
        if (next === 'versions') refreshVersions();
        if (next === 'builds') refreshBuilds();
      }} sections={[
        { id: 'memory', label: '项目记忆', icon: BookOpen },
        { id: 'prompt', label: '构建提示词', icon: FileCode2 },
        { id: 'versions', label: '版本历史', icon: History },
        { id: 'builds', label: '构建历史', icon: Clock3 },
        { id: 'log', label: '构建日志', icon: List },
        { id: 'inferred', label: '反哺审核', icon: ShieldCheck },
      ]} />}

      <div className={workbenchView ? undefined : 'memory-layout'}>
        <div className="memory-reading">
          {reading && (workbenchView || !memoryLoaded) && <p className="ui-note" role="status">正在读取记忆资料…</p>}
          {tab === 'memory' && (!workbenchView || !reading) && (
            <div className="card memory-document">
              <div className="row memory-document-head">
                <h2><AlignLeft size={17} aria-hidden="true" />memory.md</h2>
                <div className="row" style={{ gap: 6 }}>
                  {editingMem ? (
                    <>
                      <button className="ghost" onClick={() => { setEditingMem(false); refresh(); }}>取消</button>
                      <button className="primary" onClick={saveMem}>保存</button>
                    </>
                  ) : (
                    <button className="ghost" disabled={!memoryLoaded} onClick={() => setEditingMem(true)}>
                      <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>edit</span>
                      编辑
                    </button>
                  )}
                </div>
              </div>
              {editingMem ? (
                <textarea
                  className="memory-editor" aria-label="编辑 memory.md"
                  value={memory}
                  onChange={e => setMemory(e.target.value)}
                />
              ) : (
                <>{memory ? <pre className="code" tabIndex={0} aria-label="记忆正文">{memory}</pre> : !reading && <EmptyState message={project ? "构建后，项目记忆会显示在这里。" : "请选择要查看记忆的项目。"} icon="description" />}</>
              )}
            </div>
          )}

          {tab === 'prompt' && (
            <div className="card memory-document">
              <div className="row memory-document-head">
                <h2><FileCode2 size={17} aria-hidden="true" />memory_prompt.txt</h2>
                <div className="row" style={{ gap: 6 }}>
                  {editingPrompt ? (
                    <>
                      <button className="ghost" onClick={() => { setEditingPrompt(false); refresh(); }}>取消</button>
                      <button className="primary" onClick={savePrompt}>保存</button>
                    </>
                  ) : (
                    <button className="ghost" disabled={!memoryLoaded} onClick={() => setEditingPrompt(true)}>
                      <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>edit</span>
                      编辑
                    </button>
                  )}
                </div>
              </div>
              {editingPrompt ? (
                <textarea
                  className="memory-editor" aria-label="编辑 memory_prompt.txt"
                  value={prompt}
                  onChange={e => setPrompt(e.target.value)}
                />
              ) : (
                <>{prompt ? <pre className="code" tabIndex={0} aria-label="构建提示词正文">{prompt}</pre> : !reading && <EmptyState message="暂无构建提示词。" icon="code" />}</>
              )}
            </div>
          )}

          {tab === 'log' && (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>构建日志</h3>
              {log.length === 0 ? (
                <p className="muted">无日志。点击上方按钮开始构建。</p>
              ) : (
                <pre className="code" style={{ maxHeight: 500 }}>{log.join('\n')}</pre>
              )}
            </div>
          )}

          {tab === 'versions' && (!workbenchView || !reading) && (
            <div className="card ui-legacy-table memory-history" role="region" aria-label="版本历史" tabIndex={0}>
              <div className="folder-row head">
                <div>版本</div>
                <div>创建时间</div>
                <div>来源</div>
                <div>摘要</div>
                <div></div>
              </div>
              {versions.length === 0 ? (
                <div style={{ padding: 32, textAlign: 'center' }} className="muted">暂无版本记录</div>
              ) : versions.map(v => (
                <div key={v.id} style={{ borderBottom: '1px solid var(--c-border-soft)' }}>
                  <div className="folder-row">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span className="mi" style={{ fontSize: 14, color: 'var(--c-primary)' }}>bookmark</span>
                      <code className="mono" style={{ color: 'var(--c-primary)' }}>{v.id}</code>
                    </div>
                    <div style={{ color: 'var(--c-text-3)', fontSize: 12.5 }}>{formatTimeStr(v.created_at)}</div>
                    <div>
                      <span className="tag" style={{
                        background: v.source === 'ai_build' ? 'rgba(var(--c-primary-deep-rgb),0.15)' : 'rgba(var(--c-warn-rgb),0.15)',
                        color: v.source === 'ai_build' ? 'var(--c-primary)' : 'var(--c-warn)',
                      }}>
                        {v.source === 'ai_build' ? 'AI构建' : v.source === 'user_edit' ? '用户编辑' : 'AI补充'}
                      </span>
                    </div>
                    <div className="memory-history-summary">
                      {v.summary}
                    </div>
                    <div className="ui-actions memory-history-actions">
                      <button className="ghost" style={{ padding: '4px 8px', fontSize: 11 }} aria-expanded={previewVersion?.id === v.id} onClick={() => viewVersion(v.id)}>
                        {previewVersion?.id === v.id ? '收起' : '查看'}
                      </button>
                      <button className="ghost" style={{ padding: '4px 8px', fontSize: 11, color: 'var(--c-warn)' }} onClick={() => restoreVersion(v.id)}>
                        恢复
                      </button>
                    </div>
                  </div>
                  {previewVersion?.id === v.id && (
                    <div className="memory-history-preview">
                      <pre tabIndex={0} aria-label="该版本的记忆正文" className="code">{previewVersion.memory_md || '(空)'}</pre>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {tab === 'builds' && (!workbenchView || !reading) && (
            <div className="card ui-legacy-table memory-history memory-build-history" role="region" aria-label="构建历史" tabIndex={0}>
              <div className="folder-row head">
                <div>ID</div>
                <div>开始时间</div>
                <div>耗时</div>
                <div>类型</div>
                <div>摘要</div>
                <div></div>
              </div>
              {builds.length === 0 ? (
                <div style={{ padding: 32, textAlign: 'center' }} className="muted">暂无构建记录</div>
              ) : builds.map(b => (
                <div key={b.id} style={{ borderBottom: '1px solid var(--c-border-soft)' }}>
                  <div className="folder-row">
                    <div>
                      <span className="mi" aria-hidden="true" style={{
                        fontSize: 14,
                        color: b.status === 'completed' ? 'var(--c-ok)' : b.status === 'running' ? 'var(--c-warn)' : 'var(--c-bad-soft)'
                      }}>
                        {b.status === 'completed' ? 'check_circle' : b.status === 'running' ? 'autorenew' : 'cancel'}
                      </span>
                      <span style={{ marginLeft: 4 }}>{b.id}</span>
                    </div>
                    <div style={{ color: 'var(--c-text-3)', fontSize: 12.5 }}>{formatTimeStr(b.started_at)}</div>
                    <div style={{ color: 'var(--c-text-4)' }}>{elapsed(b.started_at, b.finished_at)}</div>
                    <div>
                      <span className="tag mono" style={{
                        background: b.type === 'full' ? 'rgba(var(--c-warn-rgb),0.12)' : 'rgba(103,188,164,0.12)',
                        color: b.type === 'full' ? 'var(--c-warn)' : 'var(--c-ok)'
                      }}>
                        {b.type === 'full' ? '全量' : '增量'}
                      </span>
                    </div>
                    <div className="memory-history-summary">
                      {b.summary}
                      {b.version_id && (
                        <span style={{ marginLeft: 6, fontSize: 10, color: 'var(--c-primary)' }}>→ {b.version_id}</span>
                      )}
                    </div>
                    <div className="ui-actions memory-history-actions">
                      <button className="ghost" style={{ padding: '4px 8px', fontSize: 11 }} aria-expanded={previewBuild?.id === b.id} onClick={() => viewBuild(b.id)}>
                        {previewBuild?.id === b.id ? '收起' : '详情'}
                      </button>
                      {b.status === 'completed' && b.version_id && (
                        <button
                          className="ghost"
                          style={{ padding: '4px 8px', fontSize: 11, color: 'var(--c-warn)' }}
                          onClick={() => restoreFromBuild(b.id)}
                          title={`恢复到 ${b.version_id}`}
                        >
                          恢复
                        </button>
                      )}
                    </div>
                  </div>
                  {previewBuild?.id === b.id && (
                    <div className="memory-history-preview">
                      <pre tabIndex={0} aria-label="本次构建的详细日志" className="code">
                        {(previewBuild.log || []).join('\n') || '（无详细日志）'}
                      </pre>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {tab === 'inferred' && <InferredReviewPanel {...inferredReview} />}
        </div>
        {showBuild && <aside className="memory-tools" aria-label="构建与进度">
          <section ref={buildOptions} tabIndex={-1} aria-label="AI 记忆构建选项" className="card memory-build-panel">
            {!workbenchView && <PanelHeading title="构建 AI 记忆" />}
            <fieldset className="memory-build-modes">
              <legend>构建方式</legend>
              <label data-selected={incremental}>
                <input type="radio" name="buildMode" checked={incremental} disabled={busy}
                  onChange={() => { setIncremental(true); setRebuildAll(false); }} />
                <span><strong>增量构建</strong><small>处理新增或变更的文件，保留已有记忆。</small></span>
              </label>
              <label data-selected={rebuildAll}>
                <input type="radio" name="buildMode" checked={rebuildAll} disabled={busy}
                  onChange={() => { setIncremental(false); setRebuildAll(true); }} />
                <span><strong>强制完全重建</strong><small>清空摘要与向量缓存，重新处理全部文件。</small></span>
              </label>
            </fieldset>
            <div className="memory-build-actions">
              <AiModelSelect value={selectedModel} onChange={setSelectedModel} defaultModel={defaultModel}
                disabled={busy || !project || cooldown} title="选择构建 AI 记忆模型" />
              <button type="button" className="primary" onClick={build} disabled={busy || checkingBuild || !project || cooldown}>
                <Wrench size={16} aria-hidden="true" />
                {busy ? '构建中…' : checkingBuild ? '读取构建状态…' : cooldown ? '冷却中…' : '开始构建'}
              </button>
            </div>
            {!busy && lastBuild && <p className="memory-build-time"><Clock3 size={14} aria-hidden="true" />上次{lastBuild.type === 'full' ? '全量' : '增量'}构建 {formatTimeStr(lastBuild.finishedAt)}</p>}
            {cooldown && !busy && <p className="ui-note" role="status">构建刚完成，请稍等片刻再试。</p>}
          </section>

          {/* 进度卡片 */}
          {busy && buildProgress && (
            <div className="card" style={{
              marginBottom: 16,
              borderColor: buildProgress.status === 'paused' ? 'rgba(var(--c-warn-rgb),0.3)' : 'rgba(var(--c-primary-deep-rgb),0.3)',
              background: buildProgress.status === 'paused' ? 'rgba(var(--c-warn-rgb),0.05)' : 'rgba(var(--c-primary-deep-rgb),0.05)',
            }}>
              <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <h3 style={{ margin: 0, fontSize: 14 }}>
                  <span className="mi" style={{
                    fontSize: 16,
                    verticalAlign: -2,
                    marginRight: 6,
                    color: buildProgress.status === 'paused' ? 'var(--c-warn)' : 'var(--c-primary)',
                    animation: buildProgress.status === 'running' ? 'pulse 1.4s infinite' : 'none',
                  }}>
                    {buildProgress.status === 'paused' ? 'pause_circle' :
                     buildProgress.status === 'running' ? 'autorenew' : 'info'}
                  </span>
                  构建进度
                  {buildProgress.status === 'paused' && (
                    <span className="tag" style={{ marginLeft: 8, background: 'rgba(var(--c-warn-rgb),0.15)', color: 'var(--c-warn)' }}>
                      已暂停
                    </span>
                  )}
                </h3>
                <div className="row" style={{ gap: 8 }}>
                  {buildProgress.status === 'running' && (
                    <button
                      className="ghost"
                      onClick={pauseBuild}
                      style={{ padding: '4px 10px', fontSize: 12 }}
                    >
                      <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>pause</span>
                      暂停
                    </button>
                  )}
                  {buildProgress.status === 'paused' && (
                    <button
                      className="primary"
                      onClick={resumeBuild}
                      style={{ padding: '4px 10px', fontSize: 12 }}
                    >
                      <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>play_arrow</span>
                      继续
                    </button>
                  )}
                  <button
                    className="ghost"
                    onClick={cancelBuild}
                    style={{
                      padding: '4px 10px',
                      fontSize: 12,
                      color: 'var(--c-warn)',
                    }}
                  >
                    <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>stop</span>
                    取消
                  </button>
                </div>
              </div>

              {/* 进度条 */}
              <div style={{
                width: '100%',
                height: 6,
                background: 'rgba(var(--c-hover-rgb),0.1)',
                borderRadius: 3,
                marginBottom: 12,
                overflow: 'hidden',
              }}>
                <div style={{
                  width: `${buildProgress.progress_percent || 0}%`,
                  height: '100%',
                  background: buildProgress.status === 'paused'
                    ? 'linear-gradient(90deg, var(--c-warn), #f0d87a)'
                    : 'linear-gradient(90deg, var(--c-primary), #b8a5e8)',
                  borderRadius: 3,
                  transition: 'width 0.3s ease',
                }} />
              </div>

              {/* 详细信息 */}
              <div style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
                gap: 12,
                fontSize: 12,
              }}>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 4 }}>当前步骤</div>
                  <div style={{ color: 'var(--c-text)', fontWeight: 500 }}>
                    {buildProgress.step_name || '准备中...'} ({buildProgress.current_step}/{buildProgress.total_steps})
                  </div>
                </div>

                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 4 }}>文件进度</div>
                  <div style={{ color: 'var(--c-text)', fontWeight: 500 }}>
                    {buildProgress.processed_files}/{buildProgress.total_files}
                  </div>
                </div>

                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 4 }}>LLM调用</div>
                  <div style={{ color: 'var(--c-primary)', fontWeight: 500 }}>
                    {buildProgress.llm_calls} 次
                  </div>
                </div>

                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 4 }}>知识点</div>
                  <div style={{ color: 'var(--c-ok)', fontWeight: 500 }}>
                    {buildProgress.extracted_kps} 个
                  </div>
                </div>

                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 4 }}>耗时</div>
                  <div style={{ color: 'var(--c-text)', fontWeight: 500 }}>
                    {formatSeconds(buildProgress.elapsed_seconds)}
                  </div>
                </div>
              </div>

              {buildProgress.message && (
                <div style={{ marginTop: 10, fontSize: 11, color: 'var(--c-text-4)' }}>
                  <span className="mi" style={{ fontSize: 12, verticalAlign: -2, marginRight: 4 }}>info</span>
                  {buildProgress.message}
                </div>
              )}
            </div>
          )}

    {showBuild && resultStats && (
            <div className="document-stats">
              <Stat label="新增" value={resultStats.added} icon="add_circle" tone="add" />
              <Stat label="更新" value={resultStats.updated} icon="sync" tone="upd" />
              <Stat label="跳过" value={resultStats.skipped} icon="check_circle" tone="skip" />
              <Stat label="删除" value={resultStats.removed} icon="remove_circle" tone="del" />
            </div>
          )}

        </aside>}
      </div>
    </div>
  );
}
