import { useEffect, useState } from 'react';
import { NavLink } from 'react-router-dom';
import { Archive, BookOpen, Bug, ChartNoAxesColumnIncreasing, CirclePlay, Code2, Files, Folder, GitBranch, House, Image, Layers, ListChecks, MessageSquare, MonitorCheck, Settings2, Sparkles, TriangleAlert, Workflow, X } from 'lucide-react';
import { api } from '../api.js';
import { useApp } from '../context/AppContext.jsx';

const knowledge = [['folders', '目录管理', Files], ['memory', '记忆面板', Layers], ['chat', 'AI 对话', MessageSquare], ['results', 'AI 用例库', BookOpen]];
const test = [['atp/web-cases', 'WebUI 用例', MonitorCheck], ['atp/api-cases', 'API 用例', Code2], ['atp/scenarios', '场景', Workflow], ['atp/debug', '用例调试', ListChecks], ['atp/executions', '执行管理', CirclePlay]];
const quality = [['atp/reports', '报告中心', ChartNoAxesColumnIncreasing], ['atp/bugs', 'Bug 管理', Bug], ['atp/baselines', '视觉基线', Image], ['atp/regression', '回归推荐', GitBranch], ['atp/assets', '资产库', Archive]];

export function Wordmark() {
  return <span className="aurora-wordmark">
    <span className="aurora-mark" aria-hidden="true"><svg width="23" height="23" viewBox="0 0 24 24" fill="none"><path d="M14.7 7.3a6.3 6.3 0 1 0 0 9.4" stroke="white" strokeWidth="2.7" strokeLinecap="round"/><circle cx="18.9" cy="12" r="1.9" fill="#cde7ff"/></svg></span>
    <strong>CaseMindPilot</strong>
  </span>;
}

export default function Sidebar({ onDismiss }) {
  const { featureFlags } = useApp();
  const [knowledgeFlags, setKnowledgeFlags] = useState({});

  useEffect(() => {
    let active = true;
    const load = () => api.getFeatures().then(flags => { if (active) setKnowledgeFlags(flags); }).catch(() => {});
    load();
    window.addEventListener('casemind:features', load);
    return () => { active = false; window.removeEventListener('casemind:features', load); };
  }, []);

  const item = ([path, label, Icon]) => <NavLink className="aurora-nav-link" key={path} to={`/${path}`} onClick={onDismiss}><Icon size={18} strokeWidth={1.75} aria-hidden="true" /><span>{label}</span></NavLink>;
  const group = (label, items) => <div className="aurora-nav-group"><div className="aurora-nav-label">{label}</div>{items.map(item)}</div>;
  const atp = featureFlags.enable_aitestpilot;
  return <aside className="aurora-sidebar">
    <div className="aurora-brand-row">
      <NavLink to="/projects" onClick={onDismiss} className="aurora-brand-link"><Wordmark /></NavLink>
      {onDismiss && <button type="button" className="icon-btn" aria-label="关闭导航" onClick={onDismiss} data-dialog-focus><X size={18} /></button>}
    </div>
    <nav className="aurora-nav-scroll" aria-label="工作区导航">
      {group('工作区', [...(atp ? [['atp/dashboard', '工作台', House]] : []), ['projects', '项目管理', Folder]])}
      {group('需求与知识', [...knowledge, ...(knowledgeFlags.enable_case_gen_pipeline ? [['casegen', '用例流水线', Workflow]] : []), ...(knowledgeFlags.enable_conflict_detection ? [['conflicts', '冲突检测', TriangleAlert]] : [])])}
      {atp && <>{group('自动化测试', test)}{group('结果与质量', quality)}<div className="aurora-nav-assistant">{item(['atp/chat', '测试助手', Sparkles])}</div></>}
    </nav>
    <nav className="aurora-nav-footer" aria-label="设置">{item(['settings', '系统设置', Settings2])}</nav>
  </aside>;
}
