import React, { useEffect, useMemo, useState } from 'react';
import { useLLM } from '../store.js';
import { useModelList } from '../llmModels.js';

const STORAGE_PREFIX = 'casemind.aiModel.';

function uniqueModels(defaultModel, models) {
  return Array.from(new Set([defaultModel, ...models].filter(Boolean)));
}

export function useScopedLLM(scope) {
  const [baseLLM] = useLLM();
  const key = `${STORAGE_PREFIX}${scope}`;
  const [selectedModel, setSelectedModelState] = useState(() => {
    try { return localStorage.getItem(key) || ''; }
    catch { return ''; }
  });

  useEffect(() => {
    const onStorage = (e) => {
      if (e.key === key) setSelectedModelState(e.newValue || '');
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, [key]);

  const effectiveModel = selectedModel || baseLLM.model || '';
  const scopedLLM = useMemo(
    () => ({ ...baseLLM, model: effectiveModel }),
    [baseLLM, effectiveModel],
  );

  function setSelectedModel(model) {
    const next = model || '';
    setSelectedModelState(next);
    try {
      if (next) localStorage.setItem(key, next);
      else localStorage.removeItem(key);
    } catch {
      // Ignore storage failures; current component state still works.
    }
  }

  return [scopedLLM, selectedModel, setSelectedModel, baseLLM.model || ''];
}

export default function AiModelSelect({
  value,
  onChange,
  defaultModel = '',
  disabled = false,
  title = '选择本次 AI 调用模型',
  style = {},
}) {
  const listModels = useModelList();
  const models = uniqueModels(defaultModel, listModels);
  return (
    <label className="ai-model-select" title={title} style={style}>
      <span className="mi" aria-hidden="true">model_training</span>
      <select
        value={value || ''}
        onChange={e => onChange(e.target.value)}
        disabled={disabled}
        aria-label={title}
      >
        <option value="">默认模型{defaultModel ? ` · ${defaultModel}` : ''}</option>
        {models.map(m => <option key={m} value={m}>{m}</option>)}
      </select>
    </label>
  );
}
