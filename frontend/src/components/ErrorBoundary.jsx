import React from 'react';

/**
 * 渲染错误边界（bug单#20）：预览内容数据形态异常时（如 LLM 输出结构不符），
 * 在原地显示错误占位卡片，避免 React 卸载整棵树导致页面白屏。
 * 用法：<ErrorBoundary>{...可能崩溃的内容}</ErrorBoundary>
 */
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error('[ErrorBoundary]', error, info?.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 28, textAlign: 'center' }}>
          <span className="mi" style={{ fontSize: 38, color: 'var(--c-bad-soft)' }}>report</span>
          <p style={{ margin: '10px 0 4px', fontWeight: 600, color: 'var(--c-text)' }}>
            内容渲染出错，已拦截（页面其他部分不受影响）
          </p>
          <p className="muted" style={{ fontSize: 12, wordBreak: 'break-all', margin: 0 }}>
            {String(this.state.error?.message || this.state.error)}
          </p>
          <button className="ghost" style={{ marginTop: 14 }} onClick={() => this.setState({ error: null })}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>refresh</span>
            重试渲染
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
