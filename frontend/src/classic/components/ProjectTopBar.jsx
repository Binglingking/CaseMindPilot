import React, { useState } from 'react';
import { Menu } from 'lucide-react';
import { useApp } from '../../context/AppContext.jsx';
import Projects from '../pages/Projects.jsx';
import TaskFloatButton from './TaskFloat.jsx';
import { CLASSIC_THEMES, getTheme, setTheme } from '../../theme.js';
import EditionSwitch from '../../components/EditionSwitch.jsx';

/**
 * 顶部横条（bug单#2）：所有页面顶部常驻，只显示当前项目名 + 设置按钮。
 * 点「项目设置」（bug单#28）以弹窗打开项目管理（内容与原 /projects 页面完全一致）。
 * bug单#10：右上角新增主题切换下拉框。
 * bug单#22：右上角新增「浮窗」按钮（画中画全局任务浮窗）。
 */
export default function ProjectTopBar({ mobile, menuOpen, onMenu }) {
  const { currentProject } = useApp();
  const [open, setOpen] = useState(false);
  const [theme, setThemeState] = useState(getTheme());

  return (
    <>
      <div className="topbar">
        {mobile && <button type="button" className="icon-btn classic-mobile-menu" aria-label="打开导航" aria-haspopup="dialog" aria-expanded={menuOpen} onClick={onMenu}><Menu size={18} /></button>}
        <button
          type="button"
          className="topbar-project"
          onClick={() => setOpen(true)}
          title={currentProject ? '点击管理项目' : '点击选择项目'}
        >
          <span className="mi" style={{ fontSize: 20, color: 'var(--c-primary)' }}>
            {currentProject ? 'folder_special' : 'folder_off'}
          </span>
          {currentProject ? (
            <div className="topbar-meta">
              <div className="topbar-label">当前项目</div>
              <div className="topbar-name">{currentProject}</div>
            </div>
          ) : (
            <div className="topbar-meta">
              <div className="topbar-label">未选择项目</div>
              <div className="topbar-name" style={{ color: 'var(--c-text-4)', fontWeight: 500 }}>
                点击「项目设置」选择或创建项目
              </div>
            </div>
          )}
        </button>
        <div className="row classic-topbar-actions">
          <TaskFloatButton />
          <label
            className="ghost topbar-btn classic-theme"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}
            title="切换界面主题"
          >
            <span className="mi" style={{ fontSize: 18 }} aria-hidden="true">palette</span>
            <select
              aria-label="界面主题"
              value={theme}
              onChange={(e) => { setThemeState(e.target.value); setTheme(e.target.value); }}
              style={{
                background: 'transparent', color: 'var(--c-text-2)', border: 'none',
                fontSize: 13, cursor: 'pointer', fontFamily: 'inherit', padding: 0,
              }}
            >
              {CLASSIC_THEMES.map((t) => (
                <option key={t.key} value={t.key} style={{ background: 'var(--c-panel-solid)', color: 'var(--c-text)' }}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <EditionSwitch />
          <button className="ghost topbar-btn classic-project-settings" onClick={() => setOpen(true)} title="打开项目设置">
            <span className="mi" style={{ fontSize: 18 }}>tune</span>
            项目设置
          </button>
        </div>
      </div>

      {open && (
        <div className="modal-overlay" style={{ zIndex: 200 }} onClick={() => setOpen(false)}>
          <div className="modal-panel" onClick={e => e.stopPropagation()}>
            <div className="modal-head">
              <span className="mi" style={{ color: 'var(--c-primary)' }}>dashboard</span>
              <span>项目管理</span>
              <button className="icon-btn modal-close" onClick={() => setOpen(false)} title="关闭">
                <span className="mi">close</span>
              </button>
            </div>
            <div className="modal-body">
              <Projects />
            </div>
          </div>
        </div>
      )}
    </>
  );
}
