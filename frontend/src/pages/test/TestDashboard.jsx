import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Bug, ChartNoAxesColumnIncreasing, CirclePlay, Code2, MonitorCheck, SlidersHorizontal, Sparkles, Workflow } from 'lucide-react';
import { useApp } from '../../context/AppContext.jsx';
import * as atp from '../../api/atp.js';
import LoadingSpinner from '../../components/LoadingSpinner.jsx';
import ErrorMessage from '../../components/ErrorMessage.jsx';
import EmptyState from '../../components/EmptyState.jsx';
import StatusBadge from '../../components/StatusBadge.jsx';
import { Glyph, Panel, PanelHeading, RowTitle, ScrollTable } from '../../components/Workspace.jsx';
import { SHORTCUT_BY_ID, shortcutDestination } from '../../workbench/catalog.js';
import { readWorkbenchPreferences, saveWorkbenchPreferences, visibleWorkspaces } from '../../workbench/preferences.js';
import useWorkbenchSource from '../../workbench/useWorkbenchSource.js';
import KnowledgeWorkspace from '../../workbench/KnowledgeWorkspace.jsx';
import WorkbenchEditor from '../../workbench/WorkbenchEditor.jsx';

const asList = value => Array.isArray(value) ? value : (value?.items || []);
const total = value => value?.total ?? asList(value).length;
const recent = items => [...items].sort((left, right) => (Date.parse(right.created_at) || 0) - (Date.parse(left.created_at) || 0)).slice(0, 4);
const readRuns = project => atp.testRuns.list(project).then(asList);
const readRisk = project => atp.risk.dashboard(project).then(value => value.dashboard || null);
const readReports = project => atp.reports.list(project).then(value => recent(asList(value)));
const readBugs = project => atp.bugs.list(project).then(value => recent(asList(value).filter(bug => ['OPEN', 'FIXED', 'REOPENED'].includes(bug.status))));
const readMetrics = project => Promise.all([
  atp.testCases.list(project, { kind: 'web', page_size: 1 }),
  atp.testCases.list(project, { kind: 'api', page_size: 1 }),
  atp.scenarios.list(project),
]).then(([web, api, scenarios]) => ({ web: total(web), api: total(api), scenarios: asList(scenarios).length }));

function Metric({ label, value, icon, tone, note }) {
  return <Panel className="dashboard-metric">
    <div className="dashboard-metric-top"><Glyph icon={icon} tone={tone} /><small>{note}</small></div>
    <strong>{value ?? '—'}</strong><span>{label}</span>
  </Panel>;
}

function RiskOverview({ risk }) {
  const summary = risk.summary || {};
  const metrics = [['高风险', summary.high_risk, 'red'], ['中风险', summary.medium_risk, 'amber'], ['低风险', summary.low_risk, 'green'], ['平均评分', summary.average_score, 'gray']];
  return <Panel className="dashboard-risk">
    <PanelHeading title="风险概览" />
    <dl>{metrics.map(([label, value, tone]) => <div key={label} data-tone={tone}><dd>{value ?? '—'}</dd><dt>{label}</dt></div>)}</dl>
    {!!risk.top_risk_cases?.length && <details className="dashboard-risk-drill"><summary>高风险用例</summary><ul>{risk.top_risk_cases.slice(0, 5).map((item, index) => <li key={item.case_id ?? index}><span className="ui-pill" data-tone={item.risk_score >= 80 ? 'red' : item.risk_score >= 50 ? 'amber' : 'green'}>{item.risk_score}</span><span>{item.case_title}</span><small>{item.module}</small></li>)}</ul></details>}
    {!!risk.top_risk_modules?.length && <details className="dashboard-risk-drill"><summary>高风险模块</summary><div className="ui-actions">{risk.top_risk_modules.slice(0, 6).map(item => <span key={item.module} className="ui-pill">{item.module} · {item.avg_score}</span>)}</div></details>}
  </Panel>;
}

function RecentRuns({ runs, project }) {
  return <Panel className="dashboard-runs">
    <PanelHeading title="最近执行" actions={<Link className="ui-link" to="/atp/executions">执行管理 <span aria-hidden="true">→</span></Link>} />
    {!runs.length ? <EmptyState message={project ? '暂无执行记录' : '请先选择项目'} icon="play_arrow" /> : <ScrollTable label="最近执行">
      <table className="ui-table dashboard-run-table"><thead><tr><th>任务</th><th>进度</th><th>时间</th><th>结果</th></tr></thead><tbody>
        {runs.map(run => <tr key={run.id}>
          <td><Link className="dashboard-run-link" to="/atp/executions" state={{ runId: run.id }}><RowTitle title={run.name} description={<><span className="dashboard-run-kind">{run.suite_id ? '场景执行' : '临时执行'}</span>{run.created_at && <span className="dashboard-mobile-run-date">{new Date(run.created_at).toLocaleString()}</span>}</>} icon={run.suite_id ? Workflow : CirclePlay} tone={run.suite_id ? 'violet' : 'blue'} /></Link></td>
          <td>{run.progress?.current ?? 0} / {run.progress?.total ?? 0}</td>
          <td><time dateTime={run.created_at}>{run.created_at ? new Date(run.created_at).toLocaleString() : '—'}</time></td>
          <td><StatusBadge status={run.status} /></td>
        </tr>)}
      </tbody></table>
    </ScrollTable>}
  </Panel>;
}

function DataWidget({ source, title, children }) {
  if (!source.loading && !source.error) return children(source.data);
  return <Panel>
    <PanelHeading title={title} />
    {source.error ? <ErrorMessage message={source.error} onRetry={source.retry} /> : <LoadingSpinner message={`正在读取${title}…`} />}
  </Panel>;
}

function ShortcutLink({ id, project, featured, primary }) {
  const item = SHORTCUT_BY_ID.get(id);
  const Icon = item.icon;
  const destination = shortcutDestination(item, project);
  return <Link {...destination} className={featured ? `ui-button${primary ? ' ui-button-ink' : ''}` : undefined}
    title={item.project && !project ? '请先选择项目' : item.description}>
    {featured ? <Icon size={17} aria-hidden="true" /> : <Glyph icon={Icon} tone={item.tone} className="ui-glyph-small" />}{item.title}
  </Link>;
}

function WorkItems({ type, items, project }) {
  const reports = type === 'reports';
  const to = reports ? '/atp/reports' : '/atp/bugs';
  return <Panel className="workbench-items">
    <PanelHeading title={reports ? '最近报告' : '待处理缺陷'} actions={<Link className="ui-link" to={project ? to : '/projects'}>查看全部 →</Link>} />
    {!items.length ? <EmptyState message={!project ? '请先选择项目' : reports ? '暂无执行报告' : '暂无待处理缺陷'} /> : <ul>
      {items.map(item => <li key={item.id}>
        <Link to={to} state={reports ? { reportId: item.id } : { bugId: item.id }}>
          <RowTitle title={reports ? item.name || item.run_name || '执行报告' : item.title || '缺陷'}
            description={item.created_at ? new Date(item.created_at).toLocaleString() : undefined}
            icon={reports ? ChartNoAxesColumnIncreasing : Bug} tone={reports ? 'amber' : 'red'} />
          {!reports && <StatusBadge status={item.status} labels={{ OPEN: '待处理', FIXED: '待复验', REOPENED: '已重开' }} />}
        </Link>
      </li>)}
    </ul>}
  </Panel>;
}

export default function TestDashboard() {
  const { currentProject, featureFlags } = useApp();
  const [preferences, setPreferences] = useState(readWorkbenchPreferences);
  const [editor, setEditor] = useState(null);
  const [notice, setNotice] = useState('');
  const layout = visibleWorkspaces(preferences, featureFlags);
  const active = new Set([...layout.top, ...layout.main, ...layout.side]);
  const runs = useWorkbenchSource(currentProject, active.has('metrics') || active.has('recent-runs'), readRuns);
  const metrics = useWorkbenchSource(currentProject, active.has('metrics'), readMetrics);
  const risk = useWorkbenchSource(currentProject, active.has('risk'), readRisk);
  const reports = useWorkbenchSource(currentProject, active.has('recent-reports'), readReports);
  const bugs = useWorkbenchSource(currentProject, active.has('pending-bugs'), readBugs);
  const passRate = runs.data?.length ? `${Math.round(runs.data.filter(run => run.status === 'PASSED').length * 100 / runs.data.length)}%` : null;

  function saveLayout(value) {
    setPreferences(value);
    setNotice(saveWorkbenchPreferences(value) ? '工作台布局已保存。' : '布局已应用，但浏览器未允许保存。刷新后不会保留。');
    setEditor(null);
  }

  const widgets = {
    knowledge: <KnowledgeWorkspace key={currentProject} project={currentProject} tools={preferences.tools} onCustomize={() => setEditor('tools')} />,
    welcome: <section className="dashboard-hero" aria-label="欢迎区">
      <div className="dashboard-hero-copy">
        <span className="ui-pill">AI 驱动的测试工作区</span>
        <h2>CaseMindPilot</h2>
        <p>从测试用例到执行结论，在同一个工作区完成。</p>
        <div className="ui-actions">
          {layout.featured.map((id, index) => <ShortcutLink key={id} id={id} project={currentProject} featured primary={!index} />)}
        </div>
      </div>
    </section>,
    metrics: <section aria-label="项目指标">
      {metrics.error && <ErrorMessage message={`读取项目指标失败：${metrics.error}`} onRetry={metrics.retry} />}
      <div className="dashboard-metrics">
        <Metric label="WebUI 用例" value={metrics.data?.web} icon={MonitorCheck} tone="blue" note="当前项目" />
        <Metric label="API 用例" value={metrics.data?.api} icon={Code2} tone="green" note="当前项目" />
        <Metric label="测试场景" value={metrics.data?.scenarios} icon={Workflow} tone="violet" note="当前项目" />
        <Metric label="执行通过率" value={passRate} icon={ChartNoAxesColumnIncreasing} tone="amber" note={runs.error ? '执行记录读取失败' : '执行记录汇总'} />
      </div>
    </section>,
    'recent-runs': <DataWidget title="最近执行" source={runs}>{data => <RecentRuns runs={recent(data || [])} project={currentProject} />}</DataWidget>,
    risk: <DataWidget title="风险概览" source={risk}>{data => data ? <RiskOverview risk={data} /> : <Panel><PanelHeading title="风险概览" /><EmptyState message={currentProject ? '暂无风险数据' : '请先选择项目'} /></Panel>}</DataWidget>,
    'recent-reports': <DataWidget title="最近报告" source={reports}>{data => <WorkItems type="reports" items={data || []} project={currentProject} />}</DataWidget>,
    'pending-bugs': <DataWidget title="待处理缺陷" source={bugs}>{data => <WorkItems type="bugs" items={data || []} project={currentProject} />}</DataWidget>,
    assistant: <Panel className="dashboard-assistant">
      <div className="ui-row-title"><Glyph icon={Sparkles} tone="violet" /><h2 className="ui-section-title">AI 测试助手</h2></div>
      <p>用自然语言了解测试数据，定位失败原因。</p>
      <div className="dashboard-assistant-hint">例如：这次回归有哪些失败步骤？</div>
      <Link className="ui-button ui-button-ink" to={currentProject ? '/atp/chat' : '/projects'}><ArrowRight size={16} aria-hidden="true" />{currentProject ? '打开测试助手' : '先选择项目'}</Link>
    </Panel>,
    shortcuts: <Panel className="dashboard-quick"><PanelHeading title="快捷操作" actions={<button type="button" className="ui-title-button" onClick={() => setEditor('shortcuts')}>管理</button>} />
      {layout.quick.length ? <div>{layout.quick.map(id => <ShortcutLink key={id} id={id} project={currentProject} />)}</div> :
        <p className="ui-note">{layout.featured.length ? '已选的快捷操作都在欢迎区。' : '还没有快捷操作，从「管理」中添加。'}</p>}
    </Panel>,
  };

  const render = ids => ids.map(id => <div className="workbench-widget" data-widget={id} key={id}>{widgets[id]}</div>);

  return <div className="dashboard">
    <header className="workbench-toolbar"><h1>工作台</h1><button type="button" className="ui-button" onClick={() => setEditor('tools')}><SlidersHorizontal size={16} aria-hidden="true" />自定义工作台</button></header>
    {notice && <div className="workbench-save-notice" role="status">{notice}<button type="button" className="btn-sm" onClick={() => setNotice('')}>关闭</button></div>}
    {render(layout.top)}
    {(layout.main.length > 0 || layout.side.length > 0) && <div className="ui-grid dashboard-content" data-single={!layout.main.length || !layout.side.length}>
      {!!layout.main.length && <div className="ui-stack">{render(layout.main)}</div>}
      {!!layout.side.length && <div className="ui-stack">{render(layout.side)}</div>}
    </div>}
    {!active.size && <Panel><EmptyState icon="dashboard_customize" message="没有显示的模块，可随时添加。" action="选择模块" onAction={() => setEditor('widgets')} /></Panel>}
    {editor && <WorkbenchEditor preferences={preferences} flags={featureFlags} initialTab={editor} onSave={saveLayout} onClose={() => setEditor(null)} />}
  </div>;
}
