// Minimal state via localStorage + a subscriber hook.
import { useEffect, useState } from 'react';

const LS_PROJECT = 'casemind.project';
const LS_PILOT_PROJECT = 'casemindpilot.project';
const LS_LLM = 'casemind.llm';
const LS_CHATS = (project) => `casemind.chats.${project}`;
const LS_ACTIVE_CHAT = (project) => `casemind.chats.${project}.active`;
const LS_LAST = (project) => `casemind.last.${project}`;

// sessionStorage keys (per-project, cleared when browser closes)
const SS_PROJECT_KEY = (project) => `casemind.pkey.${project}`;
// localStorage keys (per-project, persists across sessions)
const LS_PROJECT_KEY = (project) => `casemind.pkey.${project}`;

export function getProject() {
  return localStorage.getItem(LS_PROJECT) || '';
}
export function setProject(name) {
  localStorage.setItem(LS_PROJECT, name || '');
  // AppContext 优先读取 casemindpilot.project；项目页若只更新旧 key，会导致
  // 页面显示项目与 ATP 请求头项目不一致，从而触发错误的 403。
  localStorage.setItem(LS_PILOT_PROJECT, name || '');
  window.dispatchEvent(new Event('casemind:project'));
  window.dispatchEvent(new Event('casemindpilot:project'));
}
export function useProject() {
  const [p, setP] = useState(getProject());
  useEffect(() => {
    const h = () => setP(getProject());
    window.addEventListener('casemind:project', h);
    return () => window.removeEventListener('casemind:project', h);
  }, []);
  return [p, setProject];
}

// 改从 localStorage 和 sessionStorage 都获取，优先 localStorage（记住密码）

export function getProjectKey(project) {
  if (!project) return '';
  return localStorage.getItem(LS_PROJECT_KEY(project))
      || sessionStorage.getItem(SS_PROJECT_KEY(project))
      || '';
}

export function isProjectKeyRemembered(project) {
  if (!project) return false;
  return !!localStorage.getItem(LS_PROJECT_KEY(project));
}

export function setProjectKey(project, key, remember = false) {
  if (!project) return;
  if (key) {
    if (remember) {
      localStorage.setItem(LS_PROJECT_KEY(project), key);
      sessionStorage.removeItem(SS_PROJECT_KEY(project));
    } else {
      sessionStorage.setItem(SS_PROJECT_KEY(project), key);
      localStorage.removeItem(LS_PROJECT_KEY(project));
    }
  } else {
    clearProjectKey(project);
  }
}

export function clearProjectKey(project) {
  if (!project) return;
  sessionStorage.removeItem(SS_PROJECT_KEY(project));
  localStorage.removeItem(LS_PROJECT_KEY(project));
}

// 仅保留 OpenRouter。历史数据如果存的是旧 provider（mimo / custom）或扁平格式，
// 读取时会被规范化回 openrouter profile。
const DEFAULT_PROFILES = {
  openrouter: { base_url: 'https://openrouter.ai/api/v1', api_key: '', model: 'openai/gpt-5.5-20260423' },
};

function cloneDefaults() {
  return Object.fromEntries(Object.entries(DEFAULT_PROFILES).map(([k, v]) => [k, { ...v }]));
}

export function getLLMStore() {
  try {
    const raw = JSON.parse(localStorage.getItem(LS_LLM) || 'null');
    if (!raw) return { active: 'openrouter', profiles: cloneDefaults() };
    const profiles = cloneDefaults();
    if (raw.profiles && raw.active) {
      // 新格式：仅合并 openrouter 配置，忽略已移除的 provider
      if (raw.profiles.openrouter) {
        profiles.openrouter = { ...profiles.openrouter, ...raw.profiles.openrouter };
      }
    } else if (raw.base_url || raw.api_key || raw.model) {
      // 旧扁平格式 → 统一迁移到 openrouter profile
      profiles.openrouter = { ...profiles.openrouter, ...raw };
    }
    return { active: 'openrouter', profiles };
  } catch {
    return { active: 'openrouter', profiles: cloneDefaults() };
  }
}

function saveLLMStore(store) {
  localStorage.setItem(LS_LLM, JSON.stringify(store));
  window.dispatchEvent(new Event('casemind:llm'));
}

export function setActiveLLMProvider(provider) {
  const s = getLLMStore();
  if (!DEFAULT_PROFILES[provider]) return; // 未知 provider 直接忽略
  if (!s.profiles[provider]) {
    s.profiles[provider] = { ...DEFAULT_PROFILES[provider] };
  }
  s.active = provider;
  saveLLMStore(s);
}

export function setLLMProfile(provider, cfg) {
  const s = getLLMStore();
  s.profiles[provider] = {
    ...(s.profiles[provider] || DEFAULT_PROFILES[provider] || DEFAULT_PROFILES.openrouter),
    ...cfg,
  };
  saveLLMStore(s);
}

export function useLLMStore() {
  const [s, setS] = useState(() => getLLMStore());
  useEffect(() => {
    const h = () => setS(getLLMStore());
    window.addEventListener('casemind:llm', h);
    return () => window.removeEventListener('casemind:llm', h);
  }, []);
  return [s, { setActive: setActiveLLMProvider, setProfile: setLLMProfile }];
}

// 向后兼容：返回"当前激活 provider 的扁平配置"。Chat / Memory 等组件继续用它。
export function getLLM() {
  const s = getLLMStore();
  return { ...(s.profiles[s.active] || DEFAULT_PROFILES.openrouter) };
}
export function setLLM(cfg) {
  const s = getLLMStore();
  s.profiles[s.active] = { ...(s.profiles[s.active] || {}), ...cfg };
  saveLLMStore(s);
}
export function useLLM() {
  const [v, setV] = useState(getLLM());
  useEffect(() => {
    const h = () => setV(getLLM());
    window.addEventListener('casemind:llm', h);
    return () => window.removeEventListener('casemind:llm', h);
  }, []);
  return [v, setLLM];
}

// --------- chats (per project) — server-primary, localStorage cache ---------

function readJSON(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key) || 'null') ?? fallback; }
  catch { return fallback; }
}

export function getChats(project) {
  if (!project) return [];
  return readJSON(LS_CHATS(project), []);
}

const chatWrites = new Map();
function syncChats(project) {
  const write = (chatWrites.get(project) || Promise.resolve()).then(async () => {
    const { api } = await import('./api.js');
    await api.saveChats(project, getChats(project), getActiveChatId(project));
  }).catch(() => {});
  chatWrites.set(project, write);
  write.then(() => { if (chatWrites.get(project) === write) chatWrites.delete(project); });
}

export function setChats(project, chats) {
  if (!project) return;
  localStorage.setItem(LS_CHATS(project), JSON.stringify(chats));
  window.dispatchEvent(new Event('casemind:chats'));
  syncChats(project);
}
export function getActiveChatId(project) {
  if (!project) return '';
  return localStorage.getItem(LS_ACTIVE_CHAT(project)) || '';
}
export function setActiveChatId(project, id) {
  if (!project) return;
  localStorage.setItem(LS_ACTIVE_CHAT(project), id || '');
  window.dispatchEvent(new Event('casemind:chats'));
  syncChats(project);
}

// 从服务端加载聊天记录（挂载时调用）
const chatLoaded = new Set();
export async function loadChatsFromServer(project) {
  if (!project || chatLoaded.has(project)) return;
  try {
    const { api } = await import('./api.js');
    const data = await api.loadChats(project);
    if (Array.isArray(data?.chats)) {
      const byId = new Map(data.chats.map(chat => [chat.id, chat]));
      for (const chat of getChats(project)) {
        const remote = byId.get(chat.id);
        if (!remote || Number(chat.updatedAt || 0) > Number(remote.updatedAt || 0)) byId.set(chat.id, chat);
      }
      localStorage.setItem(LS_CHATS(project), JSON.stringify([...byId.values()]));
      if (data.active_id) {
        localStorage.setItem(LS_ACTIVE_CHAT(project), data.active_id);
      }
      chatLoaded.add(project);
      window.dispatchEvent(new Event('casemind:chats'));
    }
  } catch (e) {
    // 网络不可用时静默失败，使用本地缓存
  }
}

export function useChats(project) {
  const [chats, setC] = useState(() => getChats(project));
  const [activeId, setA] = useState(() => getActiveChatId(project));
  const [hydrated, setHydrated] = useState('');
  useEffect(() => {
    let active = true;
    const h = () => { setC(getChats(project)); setA(getActiveChatId(project)); };
    h();
    loadChatsFromServer(project).then(() => { if (active) { h(); setHydrated(project); } });
    window.addEventListener('casemind:chats', h);
    window.addEventListener('casemind:project', h);
    return () => {
      active = false;
      window.removeEventListener('casemind:chats', h);
      window.removeEventListener('casemind:project', h);
    };
  }, [project]);
  const ready = hydrated === project;
  return [ready ? chats : getChats(project), ready ? activeId : getActiveChatId(project), {
    ready,
    save: (c) => setChats(project, c),
    setActive: (id) => setActiveChatId(project, id),
  }];
}

export function newChat(mode = 'qa') {
  return {
    id: `c_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    title: '新对话',
    mode,
    createdAt: Date.now(),
    updatedAt: Date.now(),
    messages: [], // {role: 'user'|'assistant', content, sources?, thinking?}
  };
}

// --------- stream output preference ---------
const LS_STREAM = 'casemind.stream_output';

export function getStreamOutput() {
  const v = localStorage.getItem(LS_STREAM);
  return v === 'true';
}
export function setStreamOutput(val) {
  localStorage.setItem(LS_STREAM, val ? 'true' : 'false');
  window.dispatchEvent(new Event('casemind:stream'));
}
export function useStreamOutput() {
  const [v, setV] = useState(() => getStreamOutput());
  useEffect(() => {
    const h = () => setV(getStreamOutput());
    window.addEventListener('casemind:stream', h);
    return () => window.removeEventListener('casemind:stream', h);
  }, []);
  return [v, (val) => { setStreamOutput(val); setV(val); }];
}

// --------- last results (per project) ---------

export function getLast(project) {
  if (!project) return null;
  return readJSON(LS_LAST(project), null);
}
export function setLast(project, payload) {
  if (!project) return;
  if (payload === null) localStorage.removeItem(LS_LAST(project));
  else localStorage.setItem(LS_LAST(project), JSON.stringify(payload));
  window.dispatchEvent(new Event('casemind:last'));
}
export function useLast(project) {
  const [v, setV] = useState(() => getLast(project));
  useEffect(() => {
    const h = () => setV(getLast(project));
    h();
    window.addEventListener('casemind:last', h);
    window.addEventListener('casemind:project', h);
    return () => {
      window.removeEventListener('casemind:last', h);
      window.removeEventListener('casemind:project', h);
    };
  }, [project]);
  return [v, (p) => setLast(project, p)];
}
