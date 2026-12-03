import { useEffect, useState } from 'react';
import { testCases } from '../api/atp.js';
import { PanelHeading, ScrollTable } from './Workspace.jsx';

export function useCaseSteps(testCase) {
  const [state, setState] = useState({ case: null, steps: [], error: '' });
  useEffect(() => {
    if (!testCase) return;
    let active = true;
    testCases.execSteps(testCase.id).then(data => {
      if (active) setState({ case: testCase, steps: Array.isArray(data.steps) ? data.steps : (data.steps?.requests || []), error: '' });
    }).catch(error => { if (active) setState({ case: testCase, steps: [], error: error.message }); });
    return () => { active = false; };
  }, [testCase]);
  return { ...state, loading: state.case !== testCase };
}

export function WebStepsPreview({ preview, catalog }) {
  if (preview.loading) return <p className="ui-note" role="status">正在读取执行步骤…</p>;
  if (preview.error) return <p className="ui-note" role="alert">{preview.error}</p>;
  if (!preview.steps.length) return <p className="ui-note">还没有步骤，可以录制或手工编排。</p>;
  return <ol className="ui-step-list">{preview.steps.slice(0, 4).map((step, index) => <li key={index}>
    <span className="ui-step-number">{index + 1}</span><span><strong>{catalog.find(item => item.action === step.action)?.label || step.action || '执行步骤'}</strong>
    {(step.element?.name || step.element?.selector) && <small>{step.element.name || step.element.selector}</small>}</span>
  </li>)}</ol>;
}

export function ApiStepsPreview({ preview }) {
  const [tab, setTab] = useState('参数');
  const [index, setIndex] = useState(0);
  if (preview.loading) return <p className="ui-note" role="status">正在读取请求步骤…</p>;
  if (preview.error) return <p className="ui-note" role="alert">{preview.error}</p>;
  if (!preview.steps.length) return <p className="ui-note">还没有请求步骤，请先编辑或导入请求。</p>;
  const request = preview.steps[index] || preview.steps[0];
  const rawPath = request.path || request.url || '';
  const parameters = [...new Set([...Array.from(String(rawPath).matchAll(/\{([^}]+)\}/g), match => match[1]), ...Object.keys(request.params || request.query || {})])];
  const headers = Object.keys(request.headers || {});
  const expect = request.expect || {};
  return <>
    <PanelHeading title="请求步骤" actions={preview.steps.length > 1 ? <select aria-label="请求步骤" value={index} onChange={event => setIndex(Number(event.target.value))}>{preview.steps.map((step, stepIndex) => <option key={stepIndex} value={stepIndex}>步骤 {stepIndex + 1} · {step.method}</option>)}</select> : null} />
    <div className="api-request-line"><span className="ui-pill" data-tone={request.method === 'GET' ? 'green' : 'blue'}>{request.method || '请求'}</span><code>{String(rawPath) || '未填写路径'}</code></div>
    <div className="ui-tab-strip" aria-label="请求字段">{['参数', '请求头', '断言'].map(label => <button type="button" key={label} aria-pressed={tab === label} onClick={() => setTab(label)}>{label}</button>)}</div>
    {tab === '参数' ? parameters.length ? <ScrollTable label="请求参数"><table className="ui-table"><thead><tr><th>参数名称</th><th>类型</th></tr></thead><tbody>{parameters.map(name => <tr key={name}><td><code>{name}</code></td><td>{String(rawPath).includes(`{${name}}`) ? '路径参数' : '查询参数'}</td></tr>)}</tbody></table></ScrollTable> : <p className="ui-note">没有路径或查询参数。</p>
      : tab === '请求头' ? headers.length ? <div className="ui-actions">{headers.map(name => <span className="ui-pill" data-tone="gray" key={name}>{name}</span>)}</div> : <p className="ui-note">未设置自定义请求头。</p>
      : <dl className="api-assertions"><div><dt>预期 HTTP 状态</dt><dd>{expect.status ?? 200}</dd></div>{Object.keys(expect).filter(key => key !== 'status').map(key => <div key={key}><dt>{key}</dt><dd>已配置</dd></div>)}</dl>}
  </>;
}
