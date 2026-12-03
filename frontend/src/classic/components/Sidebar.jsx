import React, { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { X } from 'lucide-react';
import { api } from "../../api.js";
import { useApp } from "../../context/AppContext.jsx";

const BASE_TABS = [
  // 项目管理已改造为顶部横条 + 弹窗（bug单#2），不再占用侧栏入口
  { id: 'folders',  label: '目录管理', icon: 'folder_open' },
  { id: 'memory',   label: '记忆面板', icon: 'psychology' },
  { id: 'chat',     label: 'AI 对话', icon: 'forum' },
  { id: 'results',  label: 'AI 用例库', icon: 'table_chart' },
];

const CASEGEN_TAB  = { id: 'casegen',   label: '用例流水线', icon: 'account_tree' };
const CONFLICT_TAB = { id: 'conflicts', label: '冲突检测',   icon: 'report_problem' };

// 四组分类：让「录制 → 调试 → 执行 → 看报告」这条主链路一眼可见。
// 「测试助手」不属于任何组，独立保留在末尾。
const ATP_GROUPS = [
  {
    label: "工作台",
    items: [{ id: 'atp/dashboard', label: '工作台', icon: 'dashboard' }],
  },
  {
    label: "用例资产",
    items: [
      // ATP 只承载两类可执行用例：WebUI（录制）与 API（结构化请求）。
      // 需求/文档统一在 CaseMind 侧（目录管理 / AI 用例库）。
      { id: 'atp/web-cases', label: 'WebUI 用例', icon: 'videocam' },
      { id: 'atp/api-cases', label: 'API 用例',   icon: 'api' },
      { id: 'atp/scenarios', label: '场景',       icon: 'playlist_play' },
    ],
  },
  {
    label: "调试与执行",
    items: [
      { id: 'atp/debug',      label: '用例调试', icon: 'bug_report' },
      { id: 'atp/executions', label: '执行管理', icon: 'play_arrow' },
    ],
  },
  {
    label: "结果与质量",
    items: [
      { id: 'atp/reports',    label: '报告中心', icon: 'insights' },
      { id: 'atp/bugs',       label: 'Bug 管理', icon: 'pest_control' },
      { id: 'atp/baselines',  label: '视觉基线', icon: 'imagesmode' },
      { id: 'atp/regression', label: '回归推荐', icon: 'auto_fix_high' },
      { id: 'atp/assets',     label: '资产库',   icon: 'inventory_2' },
    ],
  },
];

const ATP_ASSISTANT = { id: 'atp/chat', label: '测试助手', icon: 'forum' };

export default function Sidebar({ onDismiss }) {
  const { featureFlags } = useApp();
  const atpEnabled = featureFlags.enable_aitestpilot;
  const [atpOpen, setAtpOpen] = useState(true);

  const [pipelineOn, setPipelineOn] = useState(false);
  const [conflictOn, setConflictOn] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const load = () => api.getFeatures()
      .then(f => {
        if (cancelled) return;
        setPipelineOn(!!f.enable_case_gen_pipeline);
        setConflictOn(!!f.enable_conflict_detection);
      })
      .catch(() => {});
    load();
    window.addEventListener('casemind:features', load);
    return () => {
      cancelled = true;
      window.removeEventListener('casemind:features', load);
    };
  }, []);

  const tabs = [
    ...BASE_TABS,
    ...(pipelineOn ? [CASEGEN_TAB]  : []),
    ...(conflictOn ? [CONFLICT_TAB] : []),
  ];

  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-icon">
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
            {/* \u6B63\u5F0F\u54C1\u724C\u56FE\u5F62\uFF1A\u5B57\u6807 C + \u5BFC\u56FE\u8282\u70B9\uFF08\u56FE\u6807\u63D0\u6848\u00B7\u65B9\u6848D\uFF09\uFF0C\u4E0E /favicon.svg \u540C\u6E90\uFF1B
                \u6E10\u53D8\u5E95\u7531 .brand-icon CSS \u63D0\u4F9B\uFF0C\u6B64\u5904\u53EA\u753B\u767D\u8272\u5B57\u5F62 */}
            <path d="M14.5 7.84 A5.44 5.44 0 1 0 14.5 16.16" fill="none"
                  stroke="var(--c-on-primary)" strokeWidth="3.4" strokeLinecap="round" />
            <circle cx="18.1" cy="12" r="1.9" fill="var(--c-on-primary)" />
          </svg>
        </div>
        <div>
          <div className="brand-title">CASEMIND PILOT</div>
          <div className="brand-sub">AI 测试工坊</div>
        </div>
        {onDismiss && <button type="button" className="icon-btn classic-nav-close" aria-label="关闭导航" data-dialog-focus onClick={onDismiss}><X size={17} /></button>}
      </div>

      <nav aria-label="工作区导航" onClick={onDismiss && (event => { if (event.target.closest('a')) onDismiss(); })}>
        <div style={{ fontSize: "10px", color: "var(--c-text-4)", letterSpacing: "0.12em", textTransform: "uppercase", padding: "6px 12px", fontFamily: "'Space Grotesk', monospace" }}>需求理解</div>
        {tabs.map(t => (
          <NavLink key={t.id} to={`/${t.id}`} className={({ isActive }) => isActive ? 'active' : ''}>
            <span className="mi">{t.icon}</span>
            <span>{t.label}</span>
          </NavLink>
        ))}

        {atpEnabled && (
          <>
            <div style={{ fontSize: "10px", color: "var(--c-text-4)", letterSpacing: "0.12em", textTransform: "uppercase", padding: "10px 12px 4px", marginTop: "4px", fontFamily: "'Space Grotesk', monospace", cursor: "pointer", display: "flex", alignItems: "center", gap: "4px", userSelect: "none" }} onClick={() => setAtpOpen(!atpOpen)}>
              <span className="mi" style={{ fontSize: "12px", transition: "transform 0.2s", transform: atpOpen ? "rotate(0deg)" : "rotate(-90deg)" }}>expand_more</span>
              自动化测试
            </div>
            {atpOpen && ATP_GROUPS.map(group => (
              <React.Fragment key={group.label}>
                <div style={{ fontSize: "10px", color: "var(--c-text-4)", letterSpacing: "0.1em", padding: "8px 12px 2px 24px", fontFamily: "'Space Grotesk', monospace" }}>
                  {group.label}
                </div>
                {group.items.map(t => (
                  <NavLink key={t.id} to={`/${t.id}`} className={({ isActive }) => isActive ? 'active' : ''}>
                    <span className="mi">{t.icon}</span>
                    <span>{t.label}</span>
                  </NavLink>
                ))}
              </React.Fragment>
            ))}
            {atpOpen && (
              <NavLink to={`/${ATP_ASSISTANT.id}`} className={({ isActive }) => isActive ? 'active' : ''}>
                <span className="mi">{ATP_ASSISTANT.icon}</span>
                <span>{ATP_ASSISTANT.label}</span>
              </NavLink>
            )}
          </>
        )}

        <NavLink key="settings" to="/settings" className={({ isActive }) => isActive ? 'active' : ''}>
          <span className="mi">settings</span>
          <span>系统设置</span>
        </NavLink>
      </nav>

      <div className="proj-slot">
        {/* 当前项目展示已移至顶部横条（bug单#2），此处仅保留用户卡片 */}
        <div className="user-card">
          <div className="avatar">P</div>
          <div style={{ minWidth: 0 }}>
            <div className="name">CaseMindPilot</div>
            <div className="role">LOCAL</div>
          </div>
        </div>
      </div>
    </aside>
  );
}
