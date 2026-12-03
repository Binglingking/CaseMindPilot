// 模型列表：内置默认值 + 运行时从后端覆盖（bug单#6）。
//
// 数据流：
//   1. 首次使用 → 内置默认值 DEFAULT_OPENROUTER_MODELS
//   2. App 启动 → fetchServerModels(api) 拉取设置页保存的列表并覆盖
//   3. 设置页保存 → setOpenRouterModels(models) 本地立即生效 + 持久化 localStorage
//
// 消费方（AiModelSelect / Settings）通过 getOpenRouterModels() 取值，
// 并监听 'casemind:llmModels' 事件在列表变化时刷新。

const STORAGE_KEY = 'casemind.llmModels';

import { useEffect, useState } from 'react';

/** 订阅模型列表的 React hook（设置页全量更新后本地立即生效）。 */
export function useModelList() {
  const [models, setModels] = useState(() => getOpenRouterModels());
  useEffect(() => {
    const upd = () => setModels(getOpenRouterModels());
    window.addEventListener('casemind:llmModels', upd);
    return () => window.removeEventListener('casemind:llmModels', upd);
  }, []);
  return models;
}

export const DEFAULT_OPENROUTER_MODELS = [
  "anthropic/claude-4.6-sonnet",
  "minimax/minimax-m2.7",
  "openai/gpt-5.4-mini",
  "openai/gpt-5.4-nano",
  "openai/gpt-5.4",
  "anthropic/claude-4.5-haiku",
  "google/gemini-3.1-flash-image-preview",
  "google/gemini-3.1-pro-preview",
  "anthropic/claude-4.7-opus",
  "bytedance-seed/seed-2.0-mini",
  "xiaomi/mimo-v2.5-pro",
  "xiaomi/mimo-v2.5",
  "openai/gpt-5.5",
  "anthropic/claude-4.6-opus",
  "google/gemini-embedding-2-preview",
  "anthropic/claude-4.8-opus",
  "minimax/minimax-m3",
  "bytedance/seedance-2.0",
  "kwaivgi/kling-v3.0-pro",
  "kwaivgi/kling-v3.0-std",
  "z-ai/glm-5.2",
  "anthropic/claude-sonnet-5",
  "openai/gpt-5.6-luna",
  "openai/gpt-5.6-terra",
  "openai/gpt-5.6-sol",
  "x-ai/grok-4.5",
  "moonshotai/kimi-k3",
  "qwen/qwen3-asr-flash-2026-02-10",
  "google/gemini-3.6-flash",
  "anthropic/claude-opus-5",
  "openai/gpt-image-2",
  "minimax/hailuo-03",
  "deepseek/deepseek-v4-flash",
  "qwen/qwen3.8-max",
  "deepseek/deepseek-v4-pro",
  "x-ai/grok-4.6",
  "z-ai/glm-5.3",
  "google/gemini-3.7-flash",
  "z-ai/glm-5.3-flash",
  "qwen/qwen3.8-flash",
];

function _loadLocal() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const arr = JSON.parse(raw);
      if (Array.isArray(arr) && arr.length) return arr;
    }
  } catch { /* ignore */ }
  return DEFAULT_OPENROUTER_MODELS;
}

let _models = _loadLocal();

export function getOpenRouterModels() {
  return _models;
}

export function setOpenRouterModels(models) {
  _models = Array.isArray(models) && models.length ? [...models] : DEFAULT_OPENROUTER_MODELS;
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(_models)); } catch { /* ignore */ }
  window.dispatchEvent(new Event('casemind:llmModels'));
}

/** 从后端拉取模型列表并覆盖本地（App 启动时调用）。传入 api 客户端避免循环依赖。 */
export async function fetchServerModels(api) {
  const r = await api.getLlmModels();
  if (Array.isArray(r.models) && r.models.length) setOpenRouterModels(r.models);
  return _models;
}
