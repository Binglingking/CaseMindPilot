import { useState } from 'react';

/**
 * 需求大纲确认卡（bug单#9.1）—— xmind 生成时 AI 先出需求大纲，人工确认后继续分模块。
 * props:
 *  - outline: string  AI 生成的需求大纲（markdown）
 *  - disabled: bool   全局 busy 时禁用
 *  - onConfirm(text): 确认大纲（text 为用户编辑后的大纲）
 *  - onCancel():      取消本轮流程
 */
export default function ReqOutlineCard({ outline, disabled, onConfirm, onCancel }) {
  const [text, setText] = useState(outline || '');

  return (
    <div className="card" style={{ padding: 14, background: 'rgba(var(--c-panel-rgb),0.55)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <span className="mi" style={{ fontSize: 18, color: 'var(--c-info)' }}>article</span>
        <b>AI 需求大纲</b>
        <span style={{ fontSize: 12, opacity: 0.6 }}>请确认或编辑后继续（生成内容将与大纲保持一致）</span>
      </div>

      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={disabled}
        spellCheck={false}
        style={{
          width: '100%', minHeight: 180, resize: 'vertical',
          background: 'rgba(var(--c-shadow-rgb),0.25)', color: 'inherit',
          border: '1px solid rgba(var(--c-hover-rgb),0.14)', borderRadius: 8,
          padding: 10, fontSize: 13, lineHeight: 1.7, fontFamily: 'inherit',
        }}
      />

      <div style={{ display: 'flex', gap: 8, marginTop: 10, justifyContent: 'flex-end' }}>
        <button className="ghost" disabled={disabled} onClick={onCancel}>取消</button>
        <button
          className="primary"
          disabled={disabled || !text.trim()}
          onClick={() => onConfirm(text.trim())}
        >
          确认大纲，继续分模块
        </button>
      </div>
    </div>
  );
}
