import React, { useEffect, useMemo, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { api } from '../api.js';
import { ArrowRight, Folder, Globe, LockKeyhole, MoreHorizontal, Plus, RefreshCw, Settings2, Trash2 } from 'lucide-react';
import DialogLayer from '../components/DialogLayer.jsx';
import PageHeader from '../components/PageHeader.jsx';
import { Glyph, SearchField } from '../components/Workspace.jsx';
import { projectEnv, testCases as atpCases } from '../api/atp.js';
import { useProject, getProjectKey, isProjectKeyRemembered, setProjectKey, clearProjectKey } from '../store.js';

function Toast({ msg, onDone }) {
  useEffect(() => {
    const t = setTimeout(onDone, 2200);
    return () => clearTimeout(t);
  }, []);
  return (
    <div className="aurora-toast" role="status">
      <span className="mi" aria-hidden="true">check_circle</span>
      {msg}
    </div>
  );
}

// M1-1：ATP 数据表名 → 中文标签（删除确认弹窗高亮展示用）
const ATP_DATA_LABELS = {
  project_env: '环境配置',
  knowledge_points: '知识点',
  test_cases: '用例（WebUI/API）',
  case_steps: '用例步骤',
  test_runs: '执行',
  test_results: '执行结果',
  bugs: 'Bug',
  reports: '报告',
  visual_baselines: '视觉基线',
  chat_messages: 'PILOT 对话',
  bug_clusters: 'Bug 聚类',
  execution_modes: '执行模式配置',
  api_keys: 'API Key',
  webhook_configs: 'Webhook',
};

export default function Projects({ embedded = false }) {
  const { state: intent } = useLocation();
  const [list, setList] = useState([]);
  const [stats, setStats] = useState({});
  const [showModal, setShowModal] = useState(!embedded && intent?.create === 'project');
  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [filter, setFilter] = useState('');
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [toast, setToast] = useState('');
  const [current, setCurrent] = useProject();
  const [busyDelete, setBusyDelete] = useState(null);
  // M1-1：删除项目二次确认（高亮将一并删除的 ATP 数据量，避免误删）
  const [delTarget, setDelTarget] = useState(null);
  const [delCounts, setDelCounts] = useState(null);
  const [delLoading, setDelLoading] = useState(false);
  const [delErr, setDelErr] = useState('');

  // 测试环境配置弹窗（M2-1 字段，Base URL 入口从设置页迁入项目管理）
  const [envTarget, setEnvTarget] = useState(null);
  const [envForm, setEnvForm] = useState(null);
  const [envCfg, setEnvCfg] = useState(false);
  const [envSaving, setEnvSaving] = useState(false);
  const [envMsg, setEnvMsg] = useState('');
  const [envErr, setEnvErr] = useState('');
  // M2-3：登录用例候选（共享登录会话：先跑登录用例，其余用例复用其登录态）
  const [envCases, setEnvCases] = useState([]);

  // 密码弹窗状态
  const [lockTarget, setLockTarget] = useState(null);
  const [lockPassword, setLockPassword] = useState('');
  const [lockOwner, setLockOwner] = useState('');
  const [lockBusy, setLockBusy] = useState(false);
  const [lockErr, setLockErr] = useState('');
  const [lockRemember, setLockRemember] = useState(false);
  const [changePwdMode, setChangePwdMode] = useState(false);
  const [lockOldPassword, setLockOldPassword] = useState('');
  const [lockNewPassword, setLockNewPassword] = useState('');

  async function refresh() {
    setErr('');
    try {
      const r = await api.listProjects();
      const projects = r.projects || [];
      setList(projects);
      const entries = await Promise.all(projects.map(async p => {
        try { return [p.name, await api.stats(p.name)]; }
        catch { return [p.name, null]; }
      }));
      setStats(Object.fromEntries(entries));
    } catch (e) { setErr(String(e.message || e)); }
  }
  useEffect(() => { refresh(); }, []);

  async function createProject() {
    setMsg(''); setErr('');
    if (!name.trim()) { setErr('请输入项目名称'); return; }
    // Base URL 必填（执行自动化前置条件）：没有协议前缀时自动补 http://
    let url = baseUrl.trim();
    if (!url) { setErr('请填写被测系统 Base URL（AI 执行测试的必需要素）'); return; }
    if (!/^https?:\/\//i.test(url)) url = `http://${url}`;
    try {
      await api.createProject(name.trim(), null, null, url);
      setMsg(`项目 ${name} 已创建`);
      setName('');
      setBaseUrl('');
      setShowModal(false);
      await refresh();
    } catch (e) { setErr(String(e.message || e)); }
  }

  // ---- 测试环境配置（Base URL / 浏览器 / 超时 / 凭证）----
  function openEnvDialog(pName) {
    setEnvTarget(pName);
    setEnvErr(''); setEnvMsg('');
    setEnvForm(null);
    projectEnv.get(pName).then(r => {
      const c = r.config || {};
      setEnvCfg(!!r.configured);
      setEnvForm({
        base_url: c.base_url || '',
        browser: c.browser || 'chromium',
        headless: c.headless !== false,
        viewport_w: c.viewport?.width ?? 1440,
        viewport_h: c.viewport?.height ?? 900,
        timeout_seconds: c.timeout_seconds ?? 30,
        max_retries: c.max_retries ?? 1,
        credentials_text: c.credentials && Object.keys(c.credentials).length
          ? JSON.stringify(c.credentials, null, 2)
          : '',
        login_case_id: c.login_case_id || '',
      });
      // M2-3：登录用例下拉 —— 同 run 其余 DOM 用例复用其登录态
      atpCases.list(pName, { page: 1, page_size: 200 })
        .then(r => setEnvCases(r.items || []))
        .catch(() => setEnvCases([]));
    }).catch(e => setEnvErr(String(e.message || e)));
  }

  async function saveEnv() {
    if (!envTarget || !envForm) return;
    const text = (envForm.credentials_text || '').trim();
    let credentials;
    if (text) {
      try { credentials = JSON.parse(text); }
      catch { setEnvErr('凭证不是合法的 JSON 对象'); return; }
      if (!credentials || typeof credentials !== 'object' || Array.isArray(credentials)) {
        setEnvErr('凭证必须是 JSON 键值对对象，例如 {"username": "demo"}');
        return;
      }
    }
    setEnvSaving(true);
    setEnvErr(''); setEnvMsg('');
    try {
      const r = await projectEnv.save({
        project_id: envTarget,
        base_url: (envForm.base_url || '').trim(),
        browser: envForm.browser,
        headless: !!envForm.headless,
        viewport_w: envForm.viewport_w,
        viewport_h: envForm.viewport_h,
        timeout_seconds: envForm.timeout_seconds,
        max_retries: envForm.max_retries,
        login_case_id: envForm.login_case_id || '',
        ...(credentials !== undefined ? { credentials } : {}),
      });
      setEnvCfg(true);
      setEnvForm(f => ({
        ...f,
        credentials_text: Object.keys(r.config?.credentials || {}).length
          ? JSON.stringify(r.config.credentials, null, 2)
          : '',
      }));
      setEnvMsg('测试环境已保存，后续执行将自动注入');
      setTimeout(() => setEnvMsg(''), 3000);
      await refresh();
    } catch (e) {
      setEnvErr(String(e.message || e));
    }
    setEnvSaving(false);
  }

  function handleSwitch(pName) {
    if (pName === current) return;
    const proj = list.find(p => p.name === pName);
    if (!proj) return;
    const remembered = getProjectKey(proj.name);
    setLockTarget({
      name: proj.name,
      has_password: proj.has_password,
      owner: proj.owner || '',
    });
    setLockPassword(remembered);
    setLockOwner('');
    setLockErr('');
    setLockRemember(isProjectKeyRemembered(proj.name));
    setChangePwdMode(false);
    setLockOldPassword('');
    setLockNewPassword('');
  }

  async function handleUnlock() {
    if (!lockTarget) return;
    setLockBusy(true);
    setLockErr('');
    try {
      if (lockTarget.has_password) {
        await api.unlockProject(lockTarget.name, lockPassword);
      } else {
        if (!lockOwner.trim()) { setLockErr('请输入所有者姓名'); setLockBusy(false); return; }
        if (lockPassword.length < 4) { setLockErr('密码至少需要4个字符'); setLockBusy(false); return; }
        await api.setProjectPassword(lockTarget.name, lockOwner.trim(), lockPassword);
      }
      setProjectKey(lockTarget.name, lockPassword, lockRemember);
      setCurrent(lockTarget.name);
      setToast(`已切换到：${lockTarget.name}`);
      setLockTarget(null);
      await refresh();
    } catch (e) {
      setLockErr(String(e.message || e));
    }
    setLockBusy(false);
  }

  async function handleChangePassword() {
    if (!lockTarget) return;
    setLockBusy(true);
    setLockErr('');
    try {
      if (!lockOldPassword) { setLockErr('请输入原密码'); setLockBusy(false); return; }
      if (lockNewPassword.length < 4) { setLockErr('新密码至少需要4个字符'); setLockBusy(false); return; }
      await api.changeProjectPassword(lockTarget.name, lockOldPassword, lockNewPassword);
      // 更新存储的密码
      setProjectKey(lockTarget.name, lockNewPassword, lockRemember);
      // 自动进入项目
      setCurrent(lockTarget.name);
      setToast(`密码已修改，已切换到：${lockTarget.name}`);
      setLockTarget(null);
      await refresh();
    } catch (e) {
      setLockErr(String(e.message || e));
    }
    setLockBusy(false);
  }

  async function handleDelete(e, pName) {
    e.stopPropagation();
    // M1-1：改为专用确认弹窗——先查 ATP 数据量并高亮展示，再让用户确认
    setDelTarget(pName);
    setDelCounts(null);
    setDelErr('');
    setDelLoading(true);
    try {
      const r = await api.projectAtpData(pName);
      setDelCounts(r.counts || {});
    } catch {
      setDelCounts({});
    }
    setDelLoading(false);
  }

  async function confirmDelete(pName) {
    setBusyDelete(pName);
    setDelTarget(null);
    try {
      await api.deleteProject(pName);
      if (current === pName) setCurrent('');
      setToast(`已删除：${pName}`);
      await refresh();
    } catch (ex) { setErr(String(ex.message || ex)); }
    setBusyDelete(null);
  }

  const userCreated = useMemo(() => list.filter(p => p.created_at), [list]);
  const autoDiscovered = useMemo(() => list.filter(p => !p.created_at), [list]);

  const filteredUser = useMemo(
    () => userCreated.filter(p => !filter || p.name.toLowerCase().includes(filter.toLowerCase())),
    [userCreated, filter],
  );
  const filteredAuto = useMemo(
    () => autoDiscovered.filter(p => !filter || p.name.toLowerCase().includes(filter.toLowerCase())),
    [autoDiscovered, filter],
  );

  function renderCard(project) {
    const projectStats = stats[project.name];
    const folders = projectStats?.folders?.length ?? 0;
    const vectors = projectStats?.vector?.num_vectors ?? projectStats?.vector?.num_chunks ?? 0;
    const active = current === project.name;
    const subtitle = [project.owner, project.has_password && '密码保护', project.created_at && `创建于 ${project.created_at.slice(0, 10)}`].filter(Boolean).join(' · ');
    return (
      <article className="project-tile ui-panel" data-active={active} key={project.name}>
        <div className="project-tile-heading">
          <Glyph icon={project.has_password ? LockKeyhole : Folder} tone={project.has_password ? 'violet' : 'blue'} />
          <div><h3>{project.name}</h3><small>{subtitle || '手动创建项目'}</small></div>
          <details className="project-menu">
            <summary className="ui-button ui-icon-button" title="项目操作" aria-label={`${project.name}的操作`}><MoreHorizontal size={17} /></summary>
            <button className="danger-ghost" onClick={event => { event.currentTarget.closest('details').open = false; handleDelete(event, project.name); }} disabled={busyDelete === project.name}><Trash2 size={14} aria-hidden="true" />删除项目</button>
          </details>
        </div>
        <div className="project-tile-url"><Globe size={15} aria-hidden="true" /><span title={project.base_url}>{project.env_configured ? project.base_url : '未配置测试环境'}</span></div>
        <div className="ui-note">{projectStats ? `${folders} 个目录 · ${vectors.toLocaleString()} 条索引` : '暂无索引统计'}</div>
        <footer className="project-tile-actions">
          <button className="btn-sm" onClick={() => openEnvDialog(project.name)}><Settings2 size={15} aria-hidden="true" />{project.env_configured ? '测试环境' : '配置环境'}</button>
          {active ? <span className="ui-pill ui-pill-dot">当前项目</span> : <button className="btn-sm ui-button-soft" onClick={() => handleSwitch(project.name)}>进入 <ArrowRight size={15} aria-hidden="true" /></button>}
        </footer>
      </article>
    );
  }

  const create = <button className="btn-primary" onClick={() => { setErr(''); setShowModal(true); }}><Plus size={17} aria-hidden="true" />新建项目</button>;
  return (
    <div className="projects-workspace">
      {toast && <Toast msg={toast} onDone={() => setToast('')} />}
      {!embedded && <PageHeader title="项目管理" subtitle="选择工作项目，维护测试环境和访问密码。" actions={create} />}
      <div className="ui-toolbar"><SearchField value={filter} onChange={setFilter} placeholder="搜索项目名称…" /><button className="ui-button ui-icon-button" onClick={refresh} aria-label="刷新项目"><RefreshCw size={16} /></button>{embedded && create}</div>
      {err && !showModal && <div className="ui-notice ui-notice-error" role="alert">{err}</div>}
      {msg && <div className="ui-notice" role="status">{msg}</div>}
      <section className="project-group" aria-label="我的项目">
        <div className="ui-actions project-section-heading"><h2 className="ui-section-title">我的项目</h2><span className="ui-pill" data-tone="gray">{filteredUser.length} 个</span></div>
        {filter && filteredUser.length === 0 ? <p className="ui-note">没有匹配的手动项目</p> : <div className="project-grid">
          {filteredUser.map(renderCard)}
          <button className="project-create" onClick={() => { setErr(''); setShowModal(true); }}><Glyph icon={Plus} /><strong>创建新项目</strong><small>创建后即可配置环境和导入资料</small></button>
        </div>}
      </section>
      {!!filteredAuto.length && <section className="project-group" aria-label="自动发现">
        <div className="ui-actions project-section-heading"><h2 className="ui-section-title">自动发现</h2><span className="ui-note">扫描文档目录生成，不支持删除</span></div>
        <ul className="project-discovered ui-panel">{filteredAuto.map(project => <li key={project.name}>
          <Glyph icon={Folder} tone="gray" /><strong>{project.name}</strong>
          <button className="btn-sm" onClick={() => openEnvDialog(project.name)}><Settings2 size={15} aria-hidden="true" />测试环境</button>
          {current === project.name ? <span className="ui-pill ui-pill-dot">当前项目</span> : <button className="btn-sm" onClick={() => handleSwitch(project.name)}>进入 <ArrowRight size={14} aria-hidden="true" /></button>}
        </li>)}</ul>
      </section>}

      {showModal && (
        <DialogLayer label="创建项目" onDismiss={() => setShowModal(false)}>
          <div
            className="card aurora-project-form"
            style={{ width: 440, margin: 0 }}
            onClick={e => e.stopPropagation()}
          >
            <h2>创建项目</h2>
            <div className="row">
              <input
                type="text" style={{ flex: 1, minWidth: 'auto' }}
                placeholder="项目名称（字母/数字/_/-/中文）"
                value={name}
                onChange={e => setName(e.target.value)}
                autoFocus
              />
            </div>
            <div className="row" style={{ marginTop: 10 }}>
              <input
                type="text" style={{ flex: 1, minWidth: 'auto' }}
                placeholder="被测系统 Base URL（必填，如 https://staging.example.com）"
                value={baseUrl}
                onChange={e => setBaseUrl(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') createProject(); }}
              />
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
              Base URL 是 AI 自动执行测试的目标地址，创建后可在项目卡片「测试环境」中修改。
            </div>
            {err && <p className="err" style={{ marginTop: 8 }}>{err}</p>}
            <div className="row" style={{ marginTop: 16, justifyContent: 'flex-end' }}>
              <button className="ghost" onClick={() => setShowModal(false)}>取消</button>
              <button className="primary" onClick={createProject}>创建</button>
            </div>
          </div>
        </DialogLayer>
      )}

      {/* 密码验证 / 首次设置弹窗 */}
      {lockTarget && !changePwdMode && (
        <DialogLayer label="验证项目密码" onDismiss={() => setLockTarget(null)}>
          <div
            className="card aurora-project-form"
            style={{ width: 420, margin: 0 }}
            onClick={e => e.stopPropagation()}
          >
            <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-warn)' }}>
                {lockTarget.has_password ? 'lock' : 'lock_open'}
              </span>
              {lockTarget.has_password ? '验证项目密码' : '首次设置项目密码'}
            </h2>
            <p style={{ color: 'var(--c-text-3)', fontSize: 13, marginBottom: 16 }}>
              {lockTarget.has_password
                ? `项目「${lockTarget.name}」已加密，请输入密码进入。`
                : `项目「${lockTarget.name}」尚未设置访问密码，请设置所有者姓名和密码以保护数据。`}
            </p>

            {!lockTarget.has_password && (
              <div style={{ marginBottom: 12 }}>
                <label style={{ display: 'block', fontSize: 12, color: 'var(--c-text-4)', marginBottom: 4 }}>
                  所有者姓名
                </label>
                <input
                  type="text"
                  placeholder="输入你的姓名"
                  value={lockOwner}
                  onChange={e => setLockOwner(e.target.value)}
                  style={{ width: '100%' }}
                  autoFocus
                />
              </div>
            )}

            <div style={{ marginBottom: 8 }}>
              <label style={{ display: 'block', fontSize: 12, color: 'var(--c-text-4)', marginBottom: 4 }}>
                项目密码
              </label>
              <input
                type="password"
                placeholder={lockTarget.has_password ? '输入项目密码' : '设置密码（至少4位）'}
                value={lockPassword}
                onChange={e => setLockPassword(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') handleUnlock(); }}
                style={{ width: '100%' }}
                autoFocus={!!lockTarget.has_password}
              />
            </div>

            {lockTarget.has_password && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                <label style={{
                  display: 'flex', alignItems: 'center', gap: 6,
                  fontSize: 13, color: 'var(--c-text-4)', cursor: 'pointer', userSelect: 'none',
                }}>
                  <input
                    type="checkbox"
                    checked={lockRemember}
                    onChange={e => setLockRemember(e.target.checked)}
                    style={{ accentColor: 'var(--c-primary)', width: 14, height: 14, cursor: 'pointer' }}
                  />
                  记住密码
                </label>
                <button
                  className="ghost"
                  style={{ fontSize: 12, padding: '4px 8px', color: 'var(--c-primary)' }}
                  onClick={() => {
                    setChangePwdMode(true);
                    setLockOldPassword('');
                    setLockNewPassword('');
                    setLockErr('');
                  }}
                >
                  <span className="mi" style={{ fontSize: 14, verticalAlign: -3, marginRight: 4 }}>lock_reset</span>
                  修改密码
                </button>
              </div>
            )}

            {lockErr && (
              <div style={{ color: 'var(--c-bad-soft)', fontSize: 13, marginBottom: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
                <span className="mi" style={{ fontSize: 14 }}>error</span>
                {lockErr}
              </div>
            )}

            <div className="row" style={{ marginTop: 16, justifyContent: 'flex-end' }}>
              <button className="ghost" onClick={() => setLockTarget(null)}>取消</button>
              <button
                className="primary"
                onClick={handleUnlock}
                disabled={lockBusy || !lockPassword}
              >
                {lockBusy ? '验证中...' : lockTarget.has_password ? '解锁进入' : '设置并进入'}
              </button>
            </div>
          </div>
        </DialogLayer>
      )}

      {/* 修改密码弹窗 */}
      {lockTarget && changePwdMode && (
        <DialogLayer label="修改项目密码" onDismiss={() => { setChangePwdMode(false); setLockErr(''); }}>
          <div
            className="card aurora-project-form"
            style={{ width: 420, margin: 0 }}
            onClick={e => e.stopPropagation()}
          >
            <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-warn)' }}>lock_reset</span>
              修改项目密码
            </h2>
            <p style={{ color: 'var(--c-text-3)', fontSize: 13, marginBottom: 16 }}>
              修改项目「{lockTarget.name}」的访问密码。
            </p>

            <div style={{ marginBottom: 12 }}>
              <label style={{ display: 'block', fontSize: 12, color: 'var(--c-text-4)', marginBottom: 4 }}>
                原密码
              </label>
              <input
                type="password"
                placeholder="输入当前密码"
                value={lockOldPassword}
                onChange={e => setLockOldPassword(e.target.value)}
                style={{ width: '100%' }}
                autoFocus
              />
            </div>

            <div style={{ marginBottom: 8 }}>
              <label style={{ display: 'block', fontSize: 12, color: 'var(--c-text-4)', marginBottom: 4 }}>
                新密码
              </label>
              <input
                type="password"
                placeholder="设置新密码（至少4位）"
                value={lockNewPassword}
                onChange={e => setLockNewPassword(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') handleChangePassword(); }}
                style={{ width: '100%' }}
              />
            </div>

            {lockErr && (
              <div style={{ color: 'var(--c-bad-soft)', fontSize: 13, marginBottom: 12, display: 'flex', alignItems: 'center', gap: 6 }}>
                <span className="mi" style={{ fontSize: 14 }}>error</span>
                {lockErr}
              </div>
            )}

            <div className="row" style={{ marginTop: 16, justifyContent: 'flex-end' }}>
              <button className="ghost" onClick={() => { setChangePwdMode(false); setLockErr(''); }}>返回</button>
              <button
                className="primary"
                onClick={handleChangePassword}
                disabled={lockBusy || !lockOldPassword || !lockNewPassword}
              >
                {lockBusy ? '修改中...' : '确认修改'}
              </button>
            </div>
          </div>
        </DialogLayer>
      )}

      {/* 测试环境配置弹窗（从设置页迁入：Base URL / 浏览器 / 超时 / 凭证） */}
      {/* M1-1：删除项目二次确认——高亮展示将一并清除的 ATP 数据量 */}
      {delTarget && (
        <DialogLayer label="删除项目" onDismiss={() => { setDelTarget(null); setDelCounts(null); }}>
          <div
            className="card aurora-project-form"
            style={{ width: 520, maxWidth: '92vw', border: '1px solid rgba(var(--c-bad-rgb,220,38,38),0.5)' }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--c-bad-soft)', marginTop: 0 }}>
              <span className="mi">warning</span>
              删除项目「{delTarget}」
            </h3>

            <div style={{
              padding: '10px 12px', borderRadius: 6, marginBottom: 12,
              background: 'rgba(var(--c-bad-rgb,220,38,38),0.10)',
              border: '1px solid rgba(var(--c-bad-rgb,220,38,38),0.35)',
              fontSize: 13,
            }}>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>本次将一并删除以下内容，且不可撤销：</div>
              <ul style={{ margin: 0, paddingLeft: 20, lineHeight: 1.8 }}>
                <li>记忆数据（memory.md + 文档摘要）、向量索引、输出文件</li>
                <li>对话记录</li>
                <li><strong>该项目在 AITestPilot 中的环境配置与全部执行数据</strong></li>
              </ul>
            </div>

            <div style={{ marginBottom: 12 }}>
              <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>
                AITestPilot 数据（删除后不可恢复）
              </div>
              {delLoading ? (
                <p className="muted" style={{ fontSize: 12 }}>正在统计…</p>
              ) : (delCounts && Object.keys(delCounts).length > 0) ? (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {Object.entries(delCounts).map(([k, n]) => (
                    <span key={k} className="tag" style={{
                      fontSize: 11,
                      background: 'rgba(var(--c-bad-rgb,220,38,38),0.14)',
                      color: 'var(--c-bad-soft)',
                    }}>
                      {ATP_DATA_LABELS[k] || k} {n}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="muted" style={{ fontSize: 12 }}>该项目在 AITestPilot 中没有数据</p>
              )}
            </div>

            {delErr && <p className="err">{delErr}</p>}

            <div className="row" style={{ justifyContent: 'flex-end' }}>
              <button className="ghost" onClick={() => { setDelTarget(null); setDelCounts(null); }}>
                取消
              </button>
              <button
                className="primary"
                style={{ background: 'var(--c-bad-soft)', borderColor: 'var(--c-bad-soft)' }}
                disabled={delLoading || busyDelete === delTarget}
                onClick={() => confirmDelete(delTarget)}
              >
                <span className="mi" style={{ fontSize: 14, verticalAlign: '-2px', marginRight: 4 }}>delete_forever</span>
                {busyDelete === delTarget ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        </DialogLayer>
      )}

      {/* 测试环境配置弹窗（从设置页迁入：Base URL / 浏览器 / 超时 / 凭证） */}
      {envTarget && (
        <DialogLayer label="配置测试环境" onDismiss={() => setEnvTarget(null)}>
          <div
            className="card aurora-project-form"
            style={{ width: 520, margin: 0, maxHeight: '86vh', overflowY: 'auto' }}
            onClick={e => e.stopPropagation()}
          >
            <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-primary)' }}>travel_explore</span>
              测试环境 · {envTarget}
              {envCfg && <span className="tag ok" style={{ marginLeft: 8 }}>已配置</span>}
            </h2>
            <div className="muted" style={{ fontSize: 12, lineHeight: 1.6, margin: '4px 0 12px' }}>
              配置目标系统 URL、浏览器、超时与重试后，所有执行入口（执行表单 / 一键执行 / AI 对话 / CI）
              自动注入，无需每次重输 URL；执行表单仍可为单次执行覆盖。凭证按<b>明文</b>存储（已确认的安全边界），
              仅执行时注入 Worker，不写入执行记录与回放。
            </div>

            {envErr && <p className="err" style={{ marginBottom: 8 }}>{envErr}</p>}
            {envMsg && <p className="ok" style={{ marginBottom: 8 }}>✓ {envMsg}</p>}

            {envForm && (
              <>
                <div style={{ marginBottom: 12 }}>
                  <label className="muted mono" style={{ fontSize: 11 }}>目标系统 Base URL</label>
                  <input
                    style={{ width: '100%' }}
                    value={envForm.base_url}
                    disabled={envSaving}
                    placeholder="https://staging.example.com"
                    onChange={e => setEnvForm({ ...envForm, base_url: e.target.value })}
                  />
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 12 }}>
                  <div>
                    <label className="muted mono" style={{ fontSize: 11 }}>浏览器</label>
                    <select style={{ width: '100%' }} value={envForm.browser} disabled={envSaving}
                      onChange={e => setEnvForm({ ...envForm, browser: e.target.value })}>
                      <option value="chromium">chromium</option>
                      <option value="firefox">firefox</option>
                      <option value="webkit">webkit</option>
                    </select>
                  </div>
                  <label style={{
                    display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8,
                    borderBottom: '1px solid var(--c-border)', cursor: 'pointer', userSelect: 'none',
                  }}>
                    <span>
                      <span style={{ fontSize: 13, fontWeight: 500 }}>无头模式</span>
                      <span className="muted" style={{ display: 'block', fontSize: 11, marginTop: 2 }}>
                        关闭后可观察浏览器窗口
                      </span>
                    </span>
                    <input type="checkbox" checked={!!envForm.headless} disabled={envSaving}
                      onChange={e => setEnvForm({ ...envForm, headless: e.target.checked })}
                      style={{ accentColor: 'var(--c-primary)', width: 15, height: 15, cursor: 'pointer' }} />
                  </label>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 8, marginBottom: 12 }}>
                  {[
                    ['视口宽 (px)', 'viewport_w'],
                    ['视口高 (px)', 'viewport_h'],
                    ['脚本超时 (秒)', 'timeout_seconds'],
                    ['失败重试 (次)', 'max_retries'],
                  ].map(([label, key]) => (
                    <div key={key}>
                      <label className="muted mono" style={{ fontSize: 11 }}>{label}</label>
                      <input
                        type="number"
                        style={{ width: '100%' }}
                        value={envForm[key] ?? ''}
                        disabled={envSaving}
                        min={1}
                        onChange={e => setEnvForm({ ...envForm, [key]: e.target.value })}
                      />
                    </div>
                  ))}
                </div>

                <div style={{ marginBottom: 12 }}>
                  <label className="muted mono" style={{ fontSize: 11 }}>登录凭证（JSON，明文存储）</label>
                  <textarea
                    style={{ width: '100%', minHeight: 72, fontFamily: '"Space Grotesk", monospace', fontSize: 12 }}
                    value={envForm.credentials_text}
                    disabled={envSaving}
                    placeholder={'{"username": "demo", "password": "***", "token": "..."}'}
                    spellCheck={false}
                    onChange={e => setEnvForm({ ...envForm, credentials_text: e.target.value })}
                  />
                  <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                    留空表示无凭证。凭证按已确认口径明文存储，仅在执行时注入登录脚本，不写入执行记录。
                  </div>
                </div>

                <div style={{ marginBottom: 12 }}>
                  <label className="muted mono" style={{ fontSize: 11 }}>登录用例（可选 · 共享登录会话）</label>
                  <select
                    style={{ width: '100%' }}
                    value={envForm.login_case_id || ''}
                    disabled={envSaving}
                    onChange={e => setEnvForm({ ...envForm, login_case_id: e.target.value })}
                  >
                    <option value="">不共享（每条用例各自登录）</option>
                    {envCases.map(c => (
                      <option key={c.id} value={c.id}>{c.case_id || c.id} · {c.title}</option>
                    ))}
                  </select>
                  <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                    指定一条登录用例后：该用例先执行，其登录态供本次运行的其他用例复用，
                    业务脚本无需再写登录。脚本用 CREDENTIALS 取值，不会硬编码账号密码。
                  </div>
                </div>

                <div className="row" style={{ justifyContent: 'flex-end' }}>
                  <button className="ghost" onClick={() => setEnvTarget(null)}>关闭</button>
                  <button className="primary" onClick={saveEnv} disabled={envSaving}>
                    <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
                      {envSaving ? 'hourglass_top' : 'save'}
                    </span>
                    {envSaving ? '保存中…' : '保存测试环境'}
                  </button>
                </div>
              </>
            )}
          </div>
        </DialogLayer>
      )}
    </div>
  );
}
