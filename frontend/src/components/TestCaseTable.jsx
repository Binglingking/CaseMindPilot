import React from 'react';

/**
 * 测试用例只读表。生成来源多样（标准生成 / 批次 / 用例评审 LLM 输出），
 * 字段形态不统一：steps 可能是字符串或 {action,data,expected} 字典数组，
 * 预期结果字段可能叫 expected 或 expected_result，来源可能叫 source_refs 或 source。
 * 此处统一归一化为安全文本渲染，任何形态都不能抛错（bug单#20：对象渲染导致整页白屏）。
 */

// 步骤条目 → 文本：兼容字符串 / {action,data,...} 字典（与 CaseEditorTable.stepText 口径一致）
function stepText(s) {
  if (s == null) return '';
  if (typeof s === 'object') {
    return [s.action ?? s.text ?? s.desc, s.data]
      .filter(x => x != null && String(x).trim() !== '')
      .join(' ').trim();
  }
  return String(s).trim();
}

// 任意值 → 可安全渲染的文本
function cellText(v) {
  if (v == null) return '';
  if (Array.isArray(v)) return v.map(stepText).filter(Boolean).join('\n');
  if (typeof v === 'object') return JSON.stringify(v, null, 2);
  return String(v);
}

// 步骤列表：数组逐条归一；字符串/其他 → 单条文本
function stepLines(c) {
  if (Array.isArray(c?.steps)) return c.steps.map(stepText).filter(Boolean);
  const t = cellText(c?.steps);
  return t ? [t] : [];
}

// 预期结果：expected / expected_result 兼容；为空时兜底合并 steps[*].expected（Legacy 形态）
function expectedText(c) {
  let expected = c?.expected ?? c?.expected_result ?? '';
  if (!String(Array.isArray(expected) ? expected.join('') : expected).trim()) {
    if (Array.isArray(c?.steps)) {
      const parts = c.steps
        .map(s => (s && typeof s === 'object' ? s.expected : null))
        .filter(x => x != null && String(x).trim() !== '')
        .map((x, i) => `${i + 1}. ${String(x).trim()}`);
      if (parts.length) expected = parts.join('\n');
    }
  }
  return cellText(expected);
}

export default function TestCaseTable({ cases, className }) {
  if (!cases || cases.length === 0) {
    return <p className="muted">暂无测试用例。先在 AI 对话页选择 "测试用例" 模式生成。</p>;
  }
  return (
    <table className={className}>
      <thead>
        <tr>
          <th>#</th>
          <th>目录</th>
          <th>模块</th>
          <th>子项</th>
          <th>用例名称</th>
          <th>前置条件</th>
          <th>步骤</th>
          <th>预期结果</th>
          <th>来源</th>
        </tr>
      </thead>
      <tbody>
        {cases.map((c, i) => (
          <tr key={i}>
            <td data-column="用例">{i + 1}</td>
            <td data-column="目录">{cellText(c?.catalog)}</td>
            <td data-column="模块">{cellText(c?.module)}</td>
            <td data-column="子项">{cellText(c?.sub_item)}</td>
            <td data-column="用例名称">
              {cellText(c?.name || c?.title)}
              {c?.uncertain ? <span className="tag warn" style={{ marginLeft: 6 }}>⚠ 推测</span> : null}
            </td>
            <td data-column="前置条件" style={{ whiteSpace: 'pre-wrap' }}>{cellText(c?.preconditions)}</td>
            <td data-column="步骤">
              <ol style={{ margin: 0, paddingLeft: 18 }}>
                {stepLines(c).map((s, j) => <li key={j}>{s}</li>)}
              </ol>
            </td>
            <td data-column="预期结果" style={{ whiteSpace: 'pre-wrap' }}>{expectedText(c)}</td>
            <td data-column="来源">{Array.isArray(c?.source_refs) ? c.source_refs.join('; ') : cellText(c?.source_refs || c?.source)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
