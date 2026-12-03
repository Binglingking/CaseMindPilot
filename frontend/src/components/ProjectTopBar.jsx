import { useState } from 'react';
import { ChevronDown, Folder, Menu, Settings2, SunMoon, X } from 'lucide-react';
import { useApp } from '../context/AppContext.jsx';
import Projects from '../pages/Projects.jsx';
import { THEMES, getTheme, setTheme } from '../theme.js';
import { Wordmark } from './Sidebar.jsx';
import DialogLayer from './DialogLayer.jsx';
import EditionSwitch from './EditionSwitch.jsx';
import TaskFloatButton from './TaskFloat.jsx';

export default function ProjectTopBar({ mobile, menuOpen, onMenu }) {
  const { currentProject } = useApp();
  const [open, setOpen] = useState(false);
  const [theme, setSelectedTheme] = useState(getTheme);
  return <>
    <header className="aurora-topbar">
      {mobile && <div className="aurora-mobile-brand">
        <button type="button" className="ui-button ui-icon-button" aria-label="打开导航" aria-haspopup="dialog" aria-expanded={menuOpen} onClick={onMenu}><Menu size={18} /></button>
        <Wordmark />
      </div>}
      <button type="button" className="aurora-current" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <Folder size={18} strokeWidth={1.75} aria-hidden="true" />
        <span>当前项目</span>
        <strong title={currentProject}>{currentProject || '选择项目'}</strong>
        <ChevronDown size={13} aria-hidden="true" />
      </button>
      <div className="aurora-topbar-actions">
        {!mobile && <button type="button" className="ui-button" onClick={() => setOpen(true)} aria-haspopup="dialog"><Settings2 size={16} aria-hidden="true" />项目设置</button>}
        <TaskFloatButton />
        <label className="ui-button ui-icon-button aurora-theme" title="切换主题">
          <SunMoon size={17} aria-hidden="true" />
          <select aria-label="界面主题" value={theme} onChange={event => { setSelectedTheme(event.target.value); setTheme(event.target.value); }}>
            {THEMES.map(option => <option key={option.key} value={option.key}>{option.label}</option>)}
          </select>
        </label>
        <EditionSwitch />
      </div>
    </header>
    {open && <DialogLayer label="项目管理" onDismiss={() => setOpen(false)}>
      <div className="modal-panel aurora-project-dialog">
        <div className="modal-head"><Folder size={18} aria-hidden="true" /><span>项目管理</span><button type="button" className="icon-btn modal-close" data-dialog-focus aria-label="关闭项目管理" onClick={() => setOpen(false)}><X size={19} /></button></div>
        <div className="modal-body"><Projects embedded /></div>
      </div>
    </DialogLayer>}
  </>;
}
