import React, { useState, useEffect } from 'react';
import { api } from '../../api.js';
import { useLLMStore, useStreamOutput } from '../../store.js';
import { useModelList, getOpenRouterModels, setOpenRouterModels } from '../../llmModels.js';
import { put } from '../../api/client.js';
import { ATP_V1_API_BASE } from '../../config.js';

const PROVIDERS = {
  openrouter: {
    label: 'OpenRouter',
    icon: 'hub',
    sub: '自动路由全球顶尖大模型节点，优化成本。',
  },
};

/** 模型列表全量更新（bug单#6）：一行一个模型，保存后全平台下拉统一生效。 */
function ModelListCard() {
  const [text, setText] = useState(() => getOpenRouterModels().join('\n'));
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => {
    const upd = () => setText(getOpenRouterModels().join('\n'));
    window.addEventListener('casemind:llmModels', upd);
    return () => window.removeEventListener('casemind:llmModels', upd);
  }, []);

  async function save() {
    setSaving(true);
    setMsg('');
    setErr('');
    const models = Array.from(new Set(
      text.split('\n').map(s => s.trim()).filter(Boolean),
    ));
    if (!models.length) {
      setErr('请至少填写一个模型');
      setSaving(false);
      return;
    }
    try {
      const r = await api.updateLlmModels(models);
      setOpenRouterModels(r.models);
      setText(r.models.join('\n'));
      setMsg(`已保存 ${r.models.length} 个模型，全平台下拉已同步`);
      setTimeout(() => setMsg(''), 3000);
    } catch (e) {
      setErr(String(e.message || e));
    }
    setSaving(false);
  }

  const count = text.split('\n').map(s => s.trim()).filter(Boolean).length;
  return (
    <div className="card" style={{ margin: 0, marginBottom: 16 }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="mi" style={{ color: 'var(--c-primary)' }}>list_alt</span>
        模型列表
      </h3>
      <div className="muted" style={{ marginTop: 6, marginBottom: 12, fontSize: 12, lineHeight: 1.6 }}>
        全量更新：一行一个模型 ID，保存后替换整个列表（去重保序），所有页面的 AI 模型下拉统一生效。
      </div>
      {err && <div className="err" style={{ marginBottom: 8 }}>{err}</div>}
      {msg && <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--c-ok)' }}>✓ {msg}</div>}
      <textarea
        style={{ width: '100%', minHeight: 200, fontFamily: '"Space Grotesk", monospace', fontSize: 12, lineHeight: 1.7 }}
        value={text}
        onChange={e => setText(e.target.value)}
        placeholder={'anthropic/claude-sonnet-5\nz-ai/glm-5.3-flash\n…'}
        spellCheck={false}
      />
      <div style={{ marginTop: 10, display: 'flex', gap: 8, alignItems: 'center' }}>
        <button className="primary" onClick={save} disabled={saving} style={{ padding: '6px 16px', fontSize: 13 }}>
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
            {saving ? 'hourglass_top' : 'save'}
          </span>
          {saving ? '保存中…' : '保存模型列表'}
        </button>
        <span className="muted" style={{ fontSize: 11 }}>当前 {count} 个模型</span>
      </div>
    </div>
  );
}

/** 图片识别模型（视觉兜底，bug单#29）：所选模型不支持图片输入时自动换用它重试一次。 */
function ImageModelCard() {
  const models = useModelList();
  const [model, setModel] = useState('');
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  useEffect(() => {
    api.getImageModel().then(r => setModel(r.model || '')).catch(() => {});
  }, []);

  async function change(next) {
    setModel(next);
    setSaving(true);
    setMsg('');
    setErr('');
    try {
      await api.updateImageModel(next);
      setMsg(next ? '已保存：图片识别模型已启用' : '已清空：不启用图片识别模型');
      setTimeout(() => setMsg(''), 3000);
    } catch (e) {
      setErr(String(e.message || e));
    }
    setSaving(false);
  }

  return (
    <div className="card" style={{ margin: 0, marginBottom: 16 }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="mi" style={{ color: 'var(--c-primary)' }}>image</span>
        图片识别模型
      </h3>
      <div className="muted" style={{ marginTop: 6, marginBottom: 12, fontSize: 12, lineHeight: 1.6 }}>
        可选。对话上传图片但所选模型不支持图片解析时，自动改用该模型回答本次请求，并在消息中标注；不影响其他模型的选择，只有需要图片解析时才会用到。留空（不启用）时维持现状——提示更换支持视觉的模型。
      </div>
      {err && <div className="err" style={{ marginBottom: 8 }}>{err}</div>}
      {msg && <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--c-ok)' }}>✓ {msg}</div>}
      <select
        style={{ width: '100%' }}
        value={model}
        disabled={saving}
        onChange={e => change(e.target.value)}
      >
        <option value="">不启用（维持现状报错提示）</option>
        {models.map(m => <option key={m} value={m}>{m}</option>)}
      </select>
    </div>
  );
}

function Toggle({ checked, onChange }) {
  return (
    <button
      onClick={() => onChange(!checked)}
      style={{
        width: 44, height: 24,
        borderRadius: 12,
        border: 'none',
        background: checked ? 'linear-gradient(135deg, var(--c-primary), var(--c-primary-glow))' : 'var(--c-scroll)',
        position: 'relative', cursor: 'pointer',
        transition: 'all 160ms ease',
        boxShadow: checked ? '0 0 12px rgba(var(--c-primary-rgb),0.3)' : 'none',
      }}
    >
      <span style={{
        position: 'absolute', top: 3, left: checked ? 23 : 3,
        width: 18, height: 18, borderRadius: '50%',
        background: '#fff', transition: 'left 160ms ease',
      }} />
    </button>
  );
}

function SaveToast({ msg }) {
  return (
    <div style={{
      position: 'fixed',
      top: 20,
      left: '50%',
      transform: 'translateX(-50%)',
      zIndex: 100,
      display: 'flex',
      alignItems: 'center',
      gap: 8,
      padding: '12px 22px',
      borderRadius: 10,
      border: '1px solid rgba(var(--c-primary-rgb),0.5)',
      background: 'linear-gradient(135deg, rgba(var(--c-primary-deep-rgb),0.95), rgba(154,124,255,0.95))',
      color: '#fff',
      fontSize: 14,
      fontWeight: 700,
      boxShadow: '0 8px 32px rgba(var(--c-primary-deep-rgb),0.5)',
      animation: 'switchToastIn 0.35s cubic-bezier(0.16,1,0.3,1)',
    }}>
      <span className="mi" style={{ fontSize: 18 }}>check_circle</span>
      {msg}
    </div>
  );
}

// 识别环境变量引用：裸 NAME / $NAME / ${NAME} / ${env:NAME}
const ENV_NAME_RE = /^(?:\$\{\s*(?:env[:.])?\s*([A-Za-z_][A-Za-z0-9_]{1,63})\s*\}|\$([A-Za-z_][A-Za-z0-9_]{1,63})|([A-Z][A-Z0-9_]{1,63}))$/;

function detectEnvVar(s) {
  const v = (s || '').trim();
  if (!v) return null;
  const m = ENV_NAME_RE.exec(v);
  if (!m) return null;
  return m[1] || m[2] || m[3] || null;
}

const FEISHU_SUBFEATURES = [
  { key: 'f1_import', label: 'F1 飞书云文档导入历史用例', desc: '从多维表格/Sheet 拉取记录，复用历史用例 ingest 流水线。' },
  { key: 'f2_sync', label: 'F2 文档变更自动同步', desc: '订阅源文档变更，Webhook 触发增量重解析。需 drive:subscribe 权限。' },
  { key: 'f3_done_notify', label: 'F3 解析完成 Bot 推送', desc: '用例解析/分析完成后向负责人推送摘要卡片。' },
  { key: 'f4_error_alert', label: 'F4 异常 Warning Bot 告警', desc: '出现 error 级 warning 时自动 @负责人 告警。' },
  { key: 'f6_review_card', label: 'F6 反哺候选 Bot 审核', desc: '新 pending 知识点推卡片，支持飞书内直接「通过/拒绝」。' },
  { key: 'f8_export_sheet', label: 'F8 用例导出飞书电子表格', desc: '一键生成飞书 Sheet，返回分享链接。固定 9 列结构。' },
  { key: 'f9_im_bot', label: 'F9 AI 对话接入飞书机器人', desc: '@机器人发起多模式对话（问答/用例生成/反哺审核）。需 im:message 权限。' },
];

// ---- M4: API Key 管理 ----

function ApiKeyManager({ atpEnabled, apiPlatformEnabled }) {
  const [keys, setKeys] = useState([]);
  const [showCreate, setShowCreate] = useState(false);
  const [newKeyName, setNewKeyName] = useState('');
  const [newKeyPerms, setNewKeyPerms] = useState(['read']);
  const [createdKey, setCreatedKey] = useState(null);
  const [loading, setLoading] = useState(false);

  const loadKeys = async () => {
    try {
      const res = await api.get(`${ATP_V1_API_BASE}/keys`);
      setKeys(res.data || []);
    } catch { setKeys([]); }
  };

  useEffect(() => { if (apiPlatformEnabled) loadKeys(); }, [apiPlatformEnabled]);

  const createKey = async () => {
    if (!newKeyName.trim()) return;
    setLoading(true);
    try {
      const res = await api.post(`${ATP_V1_API_BASE}/keys`, {
        project_id: '',
        name: newKeyName.trim(),
        permissions: newKeyPerms,
      });
      setCreatedKey(res.data);
      setNewKeyName('');
      setShowCreate(false);
      loadKeys();
    } catch { alert('创建失败'); }
    setLoading(false);
  };

  const deleteKey = async (id) => {
    if (!confirm('确定删除此 API Key？')) return;
    try { await api.delete(`${ATP_V1_API_BASE}/keys/${id}`); loadKeys(); }
    catch { alert('删除失败'); }
  };

  const toggleKey = async (id, enabled) => {
    try { await api.put(`${ATP_V1_API_BASE}/keys/${id}/toggle`, { enabled }); loadKeys(); }
    catch { alert('操作失败'); }
  };

  const togglePerm = (perm) => {
    setNewKeyPerms(prev =>
      prev.includes(perm) ? prev.filter(p => p !== perm) : [...prev, perm]
    );
  };

  if (!atpEnabled || !apiPlatformEnabled) {
    return (
      <div className="card" style={{ margin: 0, opacity: 0.5 }}>
        <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="mi" style={{ color: 'var(--c-warn)' }}>vpn_key</span>
          API 密钥管理
        </h3>
        <p className="muted" style={{ fontSize: 13, margin: '8px 0 0' }}>
          请先开启「AITestPilot」总开关和「API 开放平台」子开关。
        </p>
      </div>
    );
  }

  return (
    <div className="card" style={{ margin: 0 }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        <span className="mi" style={{ color: 'var(--c-warn)' }}>vpn_key</span>
        API 密钥管理
        <span style={{ flex: 1 }} />
        <button
          onClick={() => { setShowCreate(true); setCreatedKey(null); }}
          style={{
            padding: '4px 12px', borderRadius: 6, border: '1px solid var(--c-primary)',
            background: 'transparent', color: 'var(--c-primary)', cursor: 'pointer', fontSize: 12,
          }}
        >
          <span className="mi" style={{ fontSize: 14, verticalAlign: 'middle' }}>add</span> 新建
        </button>
      </h3>

      {createdKey && (
        <div style={{
          padding: 12, borderRadius: 8, background: 'rgba(var(--c-primary-rgb),0.08)',
          border: '1px solid rgba(var(--c-primary-rgb),0.25)', marginBottom: 12,
        }}>
          <div style={{ fontWeight: 600, marginBottom: 4, color: 'var(--c-primary)' }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: 'middle', marginRight: 4 }}>check_circle</span>
            API Key 创建成功！
          </div>
          <div style={{ fontSize: 12, color: 'var(--c-text-4)', marginBottom: 8 }}>
            请立即保存此 Key，此后将无法再次查看完整 Key。
          </div>
          <div style={{
            padding: '8px 12px', borderRadius: 6, background: '#1e1c22',
            fontFamily: 'monospace', fontSize: 13, wordBreak: 'break-all',
            userSelect: 'all', color: 'var(--c-primary)',
          }}>
            {createdKey.api_key}
          </div>
          <button
            onClick={() => { navigator.clipboard.writeText(createdKey.api_key); }}
            style={{
              marginTop: 8, padding: '4px 10px', borderRadius: 4, border: 'none',
              background: 'var(--c-scroll)', color: 'var(--c-text-2)', cursor: 'pointer', fontSize: 12,
            }}
          >
            复制到剪贴板
          </button>
        </div>
      )}

      {showCreate && (
        <div style={{
          padding: 12, borderRadius: 8, background: '#1e1c22', marginBottom: 12,
          border: '1px solid var(--c-border)',
        }}>
          <div style={{ marginBottom: 8 }}>
            <label style={{ fontSize: 12, color: 'var(--c-text-4)' }}>名称</label>
            <input
              value={newKeyName}
              onChange={e => setNewKeyName(e.target.value)}
              placeholder="例如：CI Pipeline Key"
              style={{
                width: '100%', padding: '6px 10px', borderRadius: 6,
                border: '1px solid var(--c-border)', background: '#121016', color: '#e2e0e6',
                fontSize: 13, marginTop: 4, boxSizing: 'border-box',
              }}
            />
          </div>
          <div style={{ marginBottom: 8 }}>
            <label style={{ fontSize: 12, color: 'var(--c-text-4)' }}>权限</label>
            <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
              {['read', 'write', 'admin'].map(perm => (
                <button
                  key={perm}
                  onClick={() => togglePerm(perm)}
                  disabled={loading}
                  style={{
                    padding: '4px 10px', borderRadius: 4, border: '1px solid',
                    borderColor: newKeyPerms.includes(perm) ? 'var(--c-primary)' : 'var(--c-border)',
                    background: newKeyPerms.includes(perm) ? 'rgba(var(--c-primary-rgb),0.12)' : 'transparent',
                    color: newKeyPerms.includes(perm) ? 'var(--c-primary)' : 'var(--c-text-4)',
                    cursor: 'pointer', fontSize: 12,
                  }}
                >
                  {perm}
                </button>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <button
              onClick={() => setShowCreate(false)}
              style={{
                padding: '4px 12px', borderRadius: 4, border: 'none',
                background: 'var(--c-scroll)', color: 'var(--c-text-2)', cursor: 'pointer', fontSize: 12,
              }}
            >
              取消
            </button>
            <button
              onClick={createKey}
              disabled={loading || !newKeyName.trim()}
              style={{
                padding: '4px 12px', borderRadius: 4, border: 'none',
                background: 'linear-gradient(135deg, var(--c-primary), var(--c-primary-glow))',
                color: '#121016', cursor: 'pointer', fontSize: 12, fontWeight: 600,
                opacity: loading || !newKeyName.trim() ? 0.5 : 1,
              }}
            >
              {loading ? '创建中...' : '创建'}
            </button>
          </div>
        </div>
      )}

      {keys.length === 0 ? (
        <p className="muted" style={{ fontSize: 13, margin: 0 }}>暂无 API Key。创建后可用于 CI/CD 集成。</p>
      ) : (
        <div style={{ maxHeight: 300, overflowY: 'auto' }}>
          {keys.map(k => (
            <div key={k.id} style={{
              display: 'flex', justifyContent: 'space-between', alignItems: 'center',
              padding: '10px 0', borderBottom: '1px solid var(--c-border)',
            }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 500, fontSize: 13 }}>{k.name}</div>
                <div style={{ fontSize: 11, color: 'var(--c-text-4)', marginTop: 2 }}>
                  {k.key_prefix} · {k.permissions?.join(', ')} · {k.last_used_at ? `上次使用: ${k.last_used_at.slice(0, 10)}` : '未使用'}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <Toggle checked={k.enabled} onChange={v => toggleKey(k.id, v)} />
                <button
                  onClick={() => deleteKey(k.id)}
                  style={{
                    padding: '2px 6px', borderRadius: 4, border: 'none',
                    background: 'transparent', color: 'var(--c-text-4)', cursor: 'pointer',
                    fontSize: 12,
                  }}
                  title="删除"
                >
                  <span className="mi" style={{ fontSize: 16 }}>delete</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function FeishuIntegrationCard({ globalEnabled }) {
  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState('');
  const [cfg, setCfg] = useState(null);
  const [appSecretDraft, setAppSecretDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState('');
  const [testResult, setTestResult] = useState(null);

  useEffect(() => {
    if (!globalEnabled) return;
    // /api/projects 返回 {projects:[...]} 信封——当数组 map 会直接 TypeError
    api.listProjects().then(list => {
      const names = ((list && list.projects) || []).map(p => p.name || p);
      setProjects(names);
      if (names.length && !project) setProject(names[0]);
    }).catch(e => setErr(String(e.message || e)));
    // eslint-disable-next-line
  }, [globalEnabled]);

  useEffect(() => {
    if (!project) { setCfg(null); return; }
    setErr('');
    setTestResult(null);
    api.feishuGetConfig(project).then(setCfg).catch(e => setErr(String(e.message || e)));
  }, [project]);

  async function save(patch) {
    if (!project) return;
    setSaving(true);
    setErr('');
    try {
      const body = { ...patch };
      if (appSecretDraft) {
        body.app_secret = appSecretDraft;
        setAppSecretDraft('');
      }
      const next = await api.feishuSaveConfig(project, body);
      setCfg(next);
    } catch (e) {
      setErr(String(e.message || e));
    }
    setSaving(false);
  }

  async function runTest() {
    if (!project) return;
    setTestResult(null);
    try {
      const r = await api.feishuTest(project);
      setTestResult(r);
    } catch (e) {
      setTestResult({ token_ok: false, error: String(e.message || e) });
    }
  }

  if (!globalEnabled) {
    return (
      <div className="card" style={{ margin: 0, marginBottom: 16, opacity: 0.7 }}>
        <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="mi" style={{ color: '#7fb4ff' }}>integration_instructions</span>
          飞书集成
        </h3>
        <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
          请先在上方「实验性功能」中打开「飞书集成（总开关）」。
        </div>
      </div>
    );
  }

  return (
    <div className="card" style={{ margin: 0, marginBottom: 16 }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span className="mi" style={{ color: '#7fb4ff' }}>integration_instructions</span>
        飞书集成
      </h3>
      <div className="muted" style={{ fontSize: 12, lineHeight: 1.6, marginTop: 4, marginBottom: 12 }}>
        每个项目独立配置一组应用凭据；app_secret 落盘前用 Fernet 加密（若 <code className="mono">CASEMIND_MASTER_KEY</code> 未设置则降级明文存储 + 审计标记）。
      </div>

      <div style={{ marginBottom: 12 }}>
        <label className="muted mono" style={{ display: 'block', fontSize: 11, marginBottom: 4 }}>项目</label>
        <select style={{ width: '100%' }} value={project} onChange={e => setProject(e.target.value)}>
          {projects.length === 0 && <option value="">（暂无项目）</option>}
          {projects.map(p => <option key={p} value={p}>{p}</option>)}
        </select>
      </div>

      {err && <div className="err" style={{ marginBottom: 8 }}>{err}</div>}

      {cfg && (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center',
            padding: '10px 0', borderBottom: '1px solid var(--c-border)' }}>
            <div>
              <div style={{ fontWeight: 500 }}>项目级启用飞书集成</div>
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>关闭后该项目下所有飞书路由返回 403。</div>
            </div>
            <Toggle checked={!!cfg.enabled} onChange={(v) => save({ enabled: v })} />
          </div>

          <div style={{ marginTop: 12 }}>
            <label className="muted mono" style={{ fontSize: 11 }}>App ID</label>
            <input style={{ width: '100%' }} value={cfg.app_id || ''}
              onChange={e => setCfg({ ...cfg, app_id: e.target.value })}
              onBlur={() => save({ app_id: cfg.app_id || '' })}
              placeholder="cli_xxxxxxxxxxxx" />
          </div>

          <div style={{ marginTop: 12 }}>
            <label className="muted mono" style={{ fontSize: 11 }}>
              App Secret
              {cfg.app_secret_configured && <span className="tag ok" style={{ marginLeft: 8 }}>已配置</span>}
              {cfg.security_warning && <span className="tag warn" style={{ marginLeft: 8 }}>{cfg.security_warning}</span>}
            </label>
            <input style={{ width: '100%' }} type="password" value={appSecretDraft}
              onChange={e => setAppSecretDraft(e.target.value)}
              placeholder={cfg.app_secret_configured ? '（已存储，留空表示不修改）' : '填入飞书 App Secret'} />
            {appSecretDraft && (
              <button className="ghost" style={{ marginTop: 6, fontSize: 12 }}
                onClick={() => save({})} disabled={saving}>提交并加密落盘</button>
            )}
          </div>

          <div style={{ marginTop: 12, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div>
              <label className="muted mono" style={{ fontSize: 11 }}>Verify Token</label>
              <input style={{ width: '100%' }} value={cfg.verify_token || ''}
                onChange={e => setCfg({ ...cfg, verify_token: e.target.value })}
                onBlur={() => save({ verify_token: cfg.verify_token || '' })} />
            </div>
            <div>
              <label className="muted mono" style={{ fontSize: 11 }}>Encrypt Key</label>
              <input style={{ width: '100%' }} value={cfg.encrypt_key || ''}
                onChange={e => setCfg({ ...cfg, encrypt_key: e.target.value })}
                onBlur={() => save({ encrypt_key: cfg.encrypt_key || '' })} />
            </div>
          </div>

          <div style={{ marginTop: 12, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <div>
              <label className="muted mono" style={{ fontSize: 11 }}>导出文件夹 Token</label>
              <input style={{ width: '100%' }} value={cfg.folder_token || ''}
                onChange={e => setCfg({ ...cfg, folder_token: e.target.value })}
                onBlur={() => save({ folder_token: cfg.folder_token || '' })}
                placeholder="飞书云空间 folder_token，用于 F8 落盘位置" />
            </div>
            <div>
              <label className="muted mono" style={{ fontSize: 11 }}>默认群 chat_id</label>
              <input style={{ width: '100%' }} value={cfg.default_chat_id || ''}
                onChange={e => setCfg({ ...cfg, default_chat_id: e.target.value })}
                onBlur={() => save({ default_chat_id: cfg.default_chat_id || '' })} />
            </div>
          </div>

          <div style={{ marginTop: 16 }}>
            <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>负责人列表（用于 @ 提醒）</div>
            {(cfg.owners || []).map((o, i) => (
              <div key={i} style={{ display: 'flex', gap: 8, marginBottom: 6 }}>
                <input style={{ flex: 1 }} value={o.name} placeholder="姓名"
                  onChange={e => {
                    const next = [...cfg.owners]; next[i] = { ...o, name: e.target.value };
                    setCfg({ ...cfg, owners: next });
                  }}
                  onBlur={() => save({ owners: cfg.owners })} />
                <input style={{ flex: 2 }} value={o.open_id} placeholder="ou_xxxxxx"
                  onChange={e => {
                    const next = [...cfg.owners]; next[i] = { ...o, open_id: e.target.value };
                    setCfg({ ...cfg, owners: next });
                  }}
                  onBlur={() => save({ owners: cfg.owners })} />
                <button className="ghost" onClick={() => {
                  const next = (cfg.owners || []).filter((_, j) => j !== i);
                  setCfg({ ...cfg, owners: next });
                  save({ owners: next });
                }}>删</button>
              </div>
            ))}
            <button className="ghost" style={{ fontSize: 12 }} onClick={() => {
              const next = [...(cfg.owners || []), { name: '', open_id: '' }];
              setCfg({ ...cfg, owners: next });
            }}>+ 添加负责人</button>
          </div>

          <div style={{ marginTop: 16 }}>
            <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>子功能开关</div>
            {FEISHU_SUBFEATURES.map(sf => (
              <div key={sf.key} style={{
                display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                padding: '8px 0', borderBottom: '1px solid var(--c-border)',
                opacity: cfg.enabled ? 1 : 0.5,
              }}>
                <div style={{ paddingRight: 12, flex: 1 }}>
                  <div style={{ fontSize: 13, fontWeight: 500 }}>{sf.label}</div>
                  <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{sf.desc}</div>
                </div>
                <Toggle
                  checked={!!(cfg.subfeatures && cfg.subfeatures[sf.key])}
                  onChange={(v) => {
                    const nextSub = { ...(cfg.subfeatures || {}), [sf.key]: v };
                    setCfg({ ...cfg, subfeatures: nextSub });
                    save({ subfeatures: nextSub });
                  }}
                />
              </div>
            ))}
          </div>

          <div style={{ marginTop: 16 }}>
            <button className="ghost" onClick={runTest}>
              <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>cable</span>
              连接测试
            </button>
            {testResult && (
              <div style={{ marginTop: 10, padding: '10px 12px', borderRadius: 8, fontSize: 12,
                background: testResult.token_ok ? 'rgba(var(--c-ok-rgb),0.12)' : 'rgba(var(--c-bad-soft-rgb),0.12)',
                border: `1px solid ${testResult.token_ok ? 'rgba(var(--c-ok-rgb),0.4)' : 'rgba(var(--c-bad-soft-rgb),0.4)'}` }}>
                {testResult.using_mock && (
                  <div className="tag warn" style={{ marginBottom: 6 }}>Mock 模式（App ID 未填）</div>
                )}
                {testResult.error && <div className="err">{testResult.error}</div>}
                {testResult.scopes && (
                  <div className="mono" style={{ lineHeight: 1.8 }}>
                    {Object.entries(testResult.scopes).map(([k, v]) => (
                      <div key={k}>
                        <span style={{ color: v === 'ok' || v === 'mock' ? 'var(--c-ok)' : 'var(--c-bad-soft)' }}>{v}</span>
                        {' · '}{k}
                      </div>
                    ))}
                  </div>
                )}
                {testResult.security_warning && (
                  <div className="tag warn" style={{ marginTop: 8 }}>{testResult.security_warning}</div>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export default function Settings() {
  const [store, { setActive, setProfile }] = useLLMStore();
  const active = store.active;
  const activeProfile = store.profiles[active] || { base_url: '', api_key: '', model: '' };

  // 编辑态：每次切 provider 重置为该 profile
  const [draft, setDraft] = useState(activeProfile);
  useEffect(() => { setDraft(activeProfile); /* eslint-disable-next-line */ }, [active]);

  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [ctxCompress, setCtxCompress] = useState(true);
  const [streamOutput, setStreamOutput] = useStreamOutput();
  const [envDiag, setEnvDiag] = useState(null);
  const [checking, setChecking] = useState(false);

  // ---- 实验性功能 (features flag) ----
  const [features, setFeatures] = useState(null);
  const [featuresErr, setFeaturesErr] = useState('');
  const [featuresSaving, setFeaturesSaving] = useState(false);
  useEffect(() => {
    api.getFeatures().then(setFeatures).catch(e => setFeaturesErr(String(e.message || e)));
  }, []);

  async function toggleFeature(key, val) {
    if (!features) return;
    setFeaturesSaving(true);
    try {
      const next = await api.updateFeatures({ [key]: val });
      setFeatures(next);
      // 重要：case-gen 开关翻转时需让 Sidebar 重绘
      window.dispatchEvent(new Event('casemind:features'));
    } catch (e) {
      setFeaturesErr(String(e.message || e));
    }
    setFeaturesSaving(false);
  }

  const envName = detectEnvVar(draft.api_key);

  async function runEnvCheck() {
    setChecking(true);
    setEnvDiag(null);
    try {
      const r = await api.checkEnv(draft.api_key || '');
      setEnvDiag(r);
    } catch (e) {
      setEnvDiag({ verdict: 'error', hint: String(e.message || e) });
    }
    setChecking(false);
  }

  function switchProvider(key) {
    // 切换前，先把当前草稿落盘到当前 provider 的 profile，避免"切走就丢"
    if (JSON.stringify(draft) !== JSON.stringify(activeProfile)) {
      setProfile(active, draft);
    }
    setActive(key);
    setEnvDiag(null);
  }

  function save() {
    setProfile(active, draft);
    setMsg('已保存到本地');
    setTimeout(() => setMsg(''), 3000);
    // 同步 LLM 配置到 AITestPilot 后端，使 ATP 的 AI 功能也能使用同一套 Key
    put('/settings/llm', {
      base_url: draft.base_url,
      model: draft.model,
      api_key_ref: draft.api_key,
    }).then(() => {
      setMsg('保存成功');
      setErr('');
      setTimeout(() => setMsg(''), 3000);
    }).catch(e => {
      setErr('同步到后端失败：' + (e.message || e));
    });
  }

  const modelList = useModelList();
  const models = active === 'openrouter' ? modelList : [];

  return (
    <div>
      <div className="page-head">
        <div>
          <div className="page-title">设置与安全</div>
          <div className="page-sub">配置 OpenRouter 接入参数与本地数据策略。key / base_url / model 保存在当前浏览器本地。</div>
        </div>
        <button className="primary" onClick={save}>
          <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>save</span>
          保存所有
        </button>
      </div>

      {err && <div className="err" style={{ marginBottom: 8 }}>{err}</div>}

      <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 16, alignItems: 'start' }}>
        {/* Left: Provider + form */}
        <div>
          <div className="card" style={{ margin: 0, marginBottom: 16 }}>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-primary)' }}>bolt</span>
              AI 提供商
            </h3>
            <div className="provider-grid" style={{ marginTop: 12 }}>
              {Object.entries(PROVIDERS).map(([k, v]) => {
                const prof = store.profiles[k] || {};
                const hasKey = !!(prof.api_key && prof.api_key.trim());
                return (
                  <div
                    key={k}
                    className={`provider-card ${active === k ? 'active' : ''}`}
                    onClick={() => switchProvider(k)}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                      <span className="mi" style={{ color: active === k ? 'var(--c-primary)' : 'var(--c-text-4)' }}>{v.icon}</span>
                      <div className="p-name">{v.label}</div>
                      {active === k && <span className="tag info" style={{ marginLeft: 'auto' }}>已启用</span>}
                      {active !== k && hasKey && (
                        <span className="tag ok" style={{ marginLeft: 'auto', fontSize: 10 }}>已配置</span>
                      )}
                    </div>
                    <div className="p-sub">{v.sub}</div>
                  </div>
                );
              })}
            </div>

            <div style={{ marginTop: 20 }}>
              <label className="muted mono" style={{ display: 'block', fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', marginBottom: 6 }}>
                接口地址 (Base URL)
              </label>
              <div style={{ position: 'relative' }}>
                <input
                  type="text" style={{ width: '100%', paddingLeft: 36 }}
                  value={draft.base_url || ''}
                  onChange={e => setDraft({ ...draft, base_url: e.target.value })}
                />
                <span className="mi" style={{ position: 'absolute', left: 12, top: 10, color: 'var(--c-text-4)', fontSize: 16 }}>link</span>
              </div>
            </div>

            <div style={{ marginTop: 16 }}>
              <label className="muted mono" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', marginBottom: 6 }}>
                <span>密钥 (API Key) · 仅对 {PROVIDERS[active]?.label} 生效</span>
                <span style={{ color: 'var(--c-ok)' }}>
                  <span className="mi" style={{ fontSize: 12, verticalAlign: -2 }}>lock</span> 仅本地保存
                </span>
              </label>
              <div style={{ position: 'relative' }}>
                <input
                  type={showKey || !!envName ? 'text' : 'password'}
                  style={{ width: '100%', paddingLeft: 36, paddingRight: 40, fontFamily: envName ? '"Space Grotesk", monospace' : undefined }}
                  placeholder="sk-... 或环境变量引用如 ${env:OPENROUTER_API_KEY}"
                  value={draft.api_key || ''}
                  onChange={e => setDraft({ ...draft, api_key: e.target.value })}
                />
                <span className="mi" style={{ position: 'absolute', left: 12, top: 10, color: envName ? 'var(--c-ok)' : 'var(--c-text-4)', fontSize: 16 }}>
                  {envName ? 'terminal' : 'key'}
                </span>
                <button
                  className="icon-btn"
                  style={{ position: 'absolute', right: 6, top: 6 }}
                  onClick={() => setShowKey(v => !v)}
                  title={showKey ? '隐藏' : '显示'}
                >
                  <span className="mi" style={{ fontSize: 16 }}>{showKey ? 'visibility_off' : 'visibility'}</span>
                </button>
              </div>
              <div className="muted" style={{ marginTop: 6, fontSize: 12, lineHeight: 1.5 }}>
                {envName
                  ? <>
                      <span className="tag ok" style={{ marginRight: 6 }}>ENV</span>
                      检测到环境变量名 <code className="mono">{envName}</code>，后端将运行时从系统环境读取对应密钥。若未设置，<b>裸大写名</b>会被当作字面 key；<b>${'{env:NAME}'} / $NAME</b> 则会显式报错。
                    </>
                  : <>支持直接粘贴 key，或填写系统环境变量引用（例如 <code className="mono">ANTHROPIC_API_KEY</code>、<code className="mono">$ANTHROPIC_API_KEY</code>、<code className="mono">{'${env:ANTHROPIC_API_KEY}'}</code>）。</>
                }
              </div>
              <div style={{ marginTop: 10, display: 'flex', gap: 8, alignItems: 'center' }}>
                <button className="ghost" onClick={runEnvCheck} disabled={checking} style={{ padding: '4px 12px', fontSize: 12 }}>
                  <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
                    {checking ? 'hourglass_top' : 'troubleshoot'}
                  </span>
                  {checking ? '检查中…' : '检查后端能否读到该密钥'}
                </button>
                <span className="muted" style={{ fontSize: 11 }}>
                  不会把密钥回传，只返回"存在/长度"等诊断信息
                </span>
              </div>
              {envDiag && (
                <div style={{
                  marginTop: 10, padding: '10px 12px', borderRadius: 8, fontSize: 12,
                  background: envDiag.verdict === 'ok' ? 'rgba(var(--c-ok-rgb),0.12)'
                    : envDiag.verdict === 'literal' ? 'rgba(var(--c-primary-rgb),0.12)'
                    : 'rgba(var(--c-bad-soft-rgb),0.12)',
                  border: `1px solid ${envDiag.verdict === 'ok' ? 'rgba(var(--c-ok-rgb),0.4)'
                    : envDiag.verdict === 'literal' ? 'rgba(var(--c-primary-rgb),0.3)'
                    : 'rgba(var(--c-bad-soft-rgb),0.4)'}`,
                  color: 'var(--c-text)',
                }}>
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>
                    <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
                      {envDiag.verdict === 'ok' ? 'check_circle'
                        : envDiag.verdict === 'literal' ? 'info'
                        : 'error'}
                    </span>
                    {envDiag.verdict === 'ok' ? '后端已读取到密钥'
                      : envDiag.verdict === 'literal' ? '字面密钥模式'
                      : envDiag.verdict === 'empty' ? '未填写'
                      : envDiag.verdict === 'env_missing' ? '环境变量在后端进程中不可见'
                      : '诊断异常'}
                  </div>
                  <pre style={{
                    whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                    margin: 0, fontFamily: 'inherit', color: 'var(--c-text-2)', lineHeight: 1.6,
                  }}>{envDiag.hint || ''}</pre>
                  {envDiag.env_name && (
                    <div className="mono" style={{ marginTop: 6, fontSize: 11, color: 'var(--c-text-3)' }}>
                      变量名 <code>{envDiag.env_name}</code> · 后端 os.environ 中存在：
                      <b style={{ color: envDiag.present_in_process_env ? 'var(--c-ok)' : 'var(--c-bad-soft)' }}>
                        {envDiag.present_in_process_env ? '是' : '否'}
                      </b>
                      {envDiag.value_length > 0 && ` · 长度 ${envDiag.value_length}`}
                      {envDiag.case_insensitive_hits?.length > 0 && (
                        <div style={{ marginTop: 4 }}>
                          <span className="tag warn" style={{ marginRight: 6 }}>大小写不同</span>
                          {envDiag.case_insensitive_hits.join(', ')}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div style={{ marginTop: 16 }}>
              <label className="muted mono" style={{ display: 'block', fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', marginBottom: 6 }}>
                默认推理模型
              </label>
              <select
                style={{ width: '100%' }}
                value={draft.model || ''}
                onChange={e => setDraft({ ...draft, model: e.target.value })}
              >
                {models.map(m => <option key={m} value={m}>{m}</option>)}
              </select>
            </div>
          </div>

          <ModelListCard />

          <ImageModelCard />

          <div className="card" style={{ margin: 0, marginBottom: 16 }}>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-primary)' }}>science</span>
              实验性功能 (Feature Flags)
            </h3>
            <div className="muted" style={{ marginTop: 6, marginBottom: 12, fontSize: 12, lineHeight: 1.6 }}>
              这些能力属于 Step 3+ 架构升级，默认关闭；打开后若后端出错，旧流程不受影响。全局配置（所有项目共享），保存到 <code className="mono">memory/_global/features.json</code>。
            </div>
            {featuresErr && <div className="err" style={{ marginBottom: 8 }}>{featuresErr}</div>}
            {!features && !featuresErr && <div className="muted">加载中…</div>}
            {features && [
              { key: 'enable_knowledge_extraction', label: '结构化知识抽取',
                desc: 'MemoryAgent 末尾串联 KnowledgeExtractor，把 chunk 升级为 KnowledgePoint。' },
              { key: 'enable_hybrid_retrieval', label: '混合检索 (BM25 + 向量 + RRF)',
                desc: '关闭 = 仅向量；打开 = jieba 分词 BM25 + 向量 + RRF 融合。' },
              { key: 'enable_case_gen_pipeline', label: '用例生成流水线 (4 步 Map-Reduce)',
                desc: 'Slicer → Generator → Merger → Validator；打开后侧栏出现「用例流水线」。' },
              { key: 'enable_coverage_report', label: '覆盖率报告',
                desc: '三层命中（explicit / same_chunk / semantic）+ 加权分 + 模块聚合。' },
              { key: 'enable_conflict_detection', label: '跨文档冲突检测',
                desc: '扫描全部 KP，按模块分桶用向量相似度+LLM 裁判识别冲突对；打开后侧栏出现「冲突检测」。' },
              { key: 'enable_feedback_loop', label: '反馈闭环（👍/👎）',
                desc: '在「用例流水线」的用例卡片上启用反馈按钮；up-voted 用例会作为同模块 few-shot 注入 Step2 生成器。' },
              { key: 'enable_reranker', label: 'Rerank 精排（bge-reranker-base）',
                desc: '在混合检索 RRF 结果之上再跑一次 cross-encoder 重排；开启需要混合检索也开，模型首次使用时会下载权重（~300MB）。' },
              { key: 'enable_legacy_style_reference', label: '历史用例风格参考',
                desc: '把同模块/子项的历史用例作为 few-shot 注入用例生成器；同时把团队风格画像（步骤数/动词/标题格式）作为约束加到 system prompt。需先在「文件夹」上传历史 Excel/XMind。' },
              { key: 'enable_legacy_inference', label: '历史反哺候选审核',
                desc: '运行五阶段分析后，从历史用例反推得到的 InferredKnowledgePoint 进入 Memory 的「反哺审核」队列，人工 accept 后才可合入 KP 库。' },
              { key: 'enable_legacy_inference_auto_accept', label: '反哺候选自动接受（高风险）',
                desc: '高 confidence 的反哺候选直接合入 KP 库，跳过人工审核。仅当历史质量高度可信时启用。' },
              { key: 'enable_feishu_integration', label: '飞书集成（总开关）',
                desc: '打开后，每个项目可在下方「飞书集成」面板单独配置应用凭据、负责人与子功能（导入/导出/通知/IM）。凭据未就绪期间业务走 Mock 客户端，可端到端联调但不会真发请求。' },
              { key: 'enable_aitestpilot', label: 'AI 自动化测试模块',
                desc: '开启后侧边栏出现自动化测试分组，包含需求管理、用例管理、执行管理、Bug管理、报告中心、视觉基线、回归推荐和测试助手。', },
            ].map(f => (
              <div key={f.key} style={{
                display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                padding: '10px 0', borderBottom: '1px solid var(--c-border)',
                opacity: f.disabled ? 0.45 : 1,
              }}>
                <div style={{ paddingRight: 12, flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 500, fontSize: 13 }}>{f.label}</div>
                  <div className="muted" style={{ marginTop: 2, fontSize: 12 }}>{f.desc}</div>
                </div>
                <Toggle
                  checked={!!features[f.key]}
                  onChange={(v) => !f.disabled && !featuresSaving && toggleFeature(f.key, v)}
                />
              </div>
            ))}
            {/* ---- AITestPilot 子功能开关 ---- */}
            {features && [
              { key: 'enable_atp_self_healing', label: '用例自愈引擎', desc: '自动修复因页面改版导致的脚本选择器失效问题，目标自愈成功率 ≥ 80%。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_dual_mode', label: '双模执行引擎', desc: '支持快速验证（API 级）和深度验证（真实浏览器）两种执行模式。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_bug_clustering', label: 'Bug 智能聚类', desc: '将分散的 Bug 按根因自动聚类，多维分析减少重复排查。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_session_replay', label: '会话回放', desc: '每次执行全程录制，失败时一键分享给开发，包括视频、DOM、网络日志。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_root_cause', label: '智能根因分析', desc: '从单点失败诊断升级为多维度根因推理，给出最可能的代码变更位置。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_risk_driven', label: '风险驱动测试', desc: '根据风险评分自动调整执行策略，高风险用例阻塞合并，低风险降频。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_ci_integration', label: 'CI/CD 原生集成', desc: '嵌入 GitHub/GitLab PR 流程，自动触发测试并回写结果。', parent: 'enable_aitestpilot' },
              { key: 'enable_atp_api_platform', label: 'API 开放平台', desc: '将核心能力以 API 形式开放，支持其他工具和 CI/CD 流水线集成。', parent: 'enable_aitestpilot' },
            ].map(f => {
              const parentEnabled = !!(features && features[f.parent]);
              const disabled = !parentEnabled || featuresSaving;
              return (
                <div key={f.key} style={{
                  display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                  padding: '10px 0', paddingLeft: 16, borderBottom: '1px solid var(--c-border)',
                  opacity: parentEnabled ? 1 : 0.45,
                }}>
                  <div style={{ paddingRight: 12, flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 500, fontSize: 13 }}>
                      {!parentEnabled && <span className="mi" style={{ fontSize: 12, marginRight: 4, color: 'var(--c-text-4)' }}>lock</span>}
                      {f.label}
                    </div>
                    <div className="muted" style={{ marginTop: 2, fontSize: 12 }}>{f.desc}</div>
                  </div>
                  <Toggle
                    checked={!!features[f.key]}
                    onChange={(v) => !disabled && toggleFeature(f.key, v)}
                  />
                </div>
              );
            })}
          </div>

          <ApiKeyManager
            atpEnabled={!!(features && features.enable_aitestpilot)}
            apiPlatformEnabled={!!(features && features.enable_atp_api_platform)}
          />

          {/* 测试环境配置已迁入「项目管理 → 项目卡片 → 测试环境」（Base URL 随项目创建必填） */}

          <FeishuIntegrationCard
            globalEnabled={!!(features && features.enable_feishu_integration)}
          />

          <div className="card" style={{ margin: 0 }}>
            <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span className="mi" style={{ color: 'var(--c-warn)' }}>tune</span>
              运行参数
            </h3>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '12px 0', borderBottom: '1px solid var(--c-border)' }}>
              <div>
                <div style={{ fontWeight: 500 }}>启用上下文压缩 (Context Compression)</div>
                <div className="muted" style={{ marginTop: 2 }}>在发送至大模型前自动压缩，节省 token 消耗。</div>
              </div>
              <Toggle checked={ctxCompress} onChange={setCtxCompress} />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '12px 0' }}>
              <div>
                <div style={{ fontWeight: 500 }}>流式输出响应 (Stream Output)</div>
                <div className="muted" style={{ marginTop: 2 }}>以打字机流式返回正文（部分接口支持）。</div>
              </div>
              <Toggle checked={streamOutput} onChange={setStreamOutput} />
            </div>
          </div>
        </div>

        {/* Right: privacy / local data */}
        <div>
          <div className="card" style={{ margin: 0 }}>
            <div style={{ textAlign: 'center', marginBottom: 12 }}>
              <div style={{
                width: 48, height: 48, borderRadius: '50%',
                background: 'rgba(var(--c-primary-rgb),0.12)', margin: '0 auto',
                display: 'grid', placeItems: 'center',
                boxShadow: '0 0 24px rgba(var(--c-primary-rgb),0.15)',
              }}>
                <span className="mi" style={{ color: 'var(--c-primary)', fontSize: 24 }}>shield_lock</span>
              </div>
              <h3 style={{ marginTop: 12 }}>本地数据治理声明</h3>
            </div>
            <p style={{ fontSize: 13, lineHeight: 1.8, color: 'var(--c-text-2)', margin: 0 }}>
              CaseMind 采用本地加密存储与本地优先策略：
              <br /><br />
              您上传的文档（PDF / DOCX 等）仅在您本地设备上解析、向量化，<b>不会写入后端磁盘</b>。
              如需搜索则只会上传至远端以做推理、检索，但请注意不会通过记录您的机密数据。
            </p>
          </div>
        </div>
      </div>

      {msg && <SaveToast msg={msg} />}
    </div>
  );
}
