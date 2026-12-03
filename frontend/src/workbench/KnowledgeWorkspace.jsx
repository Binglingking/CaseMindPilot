import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, FolderOpen, X } from 'lucide-react';
import { RequirementsTab } from '../pages/Folders.jsx';
import Memory from '../pages/Memory.jsx';
import Chat from '../pages/Chat.jsx';
import Results from '../pages/Results.jsx';
import DialogLayer from '../components/DialogLayer.jsx';
import { Panel } from '../components/Workspace.jsx';
import { orderedToolGroups } from './preferences.js';

export default function KnowledgeWorkspace({ project, tools, onCustomize }) {
  const [groupId, setGroupId] = useState(null);
  const [lastUsed, setLastUsed] = useState({});
  const [chatBusy, setChatBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);
  const groups = orderedToolGroups(tools).filter(group => group.pinned.length);
  const group = groups.find(item => item.id === groupId) || groups[0];
  const selected = group?.pinned.find(tool => tool.id === lastUsed[group.id]) || group?.pinned[0];
  const selectedId = selected?.id;
  const currentGroup = group?.id;
  useEffect(() => {
    if (selectedId) setLastUsed(previous => previous[currentGroup] === selectedId ? previous : { ...previous, [currentGroup]: selectedId });
  }, [currentGroup, selectedId]);

  function openGroup(id) {
    setGroupId(id);
    setHasOpened(true);
    setOpen(true);
  }

  const modules = group ? <div className="knowledge-modules" role="group" aria-label="常用模块">
    {groups.map(item => <button type="button" key={item.id} aria-pressed={item.id === currentGroup} onClick={() => setGroupId(item.id)}>
      <item.icon size={19} strokeWidth={1.7} aria-hidden="true" />
      <span><strong>{item.title}</strong><small>{item.pinned.map(tool => tool.title).join(' · ')}</small></span>
    </button>)}
  </div> : null;

  const actions = group ? <div className="knowledge-actions" role="group" aria-label={group.title + '常用功能'}>
    {group.pinned.map(tool => <button type="button" key={tool.id} aria-pressed={selectedId === tool.id}
      disabled={currentGroup === 'chat' && chatBusy && selectedId !== tool.id}
      onClick={() => setLastUsed(previous => ({ ...previous, [currentGroup]: tool.id }))}>{tool.title}</button>)}
  </div> : null;

  return <>
    <Panel className="knowledge-workspace" label="常用工作区">
      <header className="knowledge-heading">
        <div><h2>常用工作区</h2><p>目录、记忆、对话与用例产出，按需打开</p></div>
        {group && <button type="button" className="ui-link knowledge-open-link" onClick={() => openGroup(group.id)}>打开工作区<ArrowUpRight size={15} aria-hidden="true" /></button>}
      </header>
      {!group ? <div className="knowledge-empty"><p>还没有选入工作台的功能。</p><button type="button" className="ui-button" onClick={onCustomize}>选择常用功能</button></div> :
        <div className="knowledge-launchers" role="group" aria-label="打开常用模块">
          {groups.map(item => <button type="button" key={item.id} onClick={() => openGroup(item.id)}>
            <item.icon size={18} strokeWidth={1.7} aria-hidden="true" />
            <span>{item.title}</span><small>{item.pinned.length} 项</small>
          </button>)}
        </div>}
    </Panel>

    <DialogLayer label="常用工作区" className="knowledge-dialog" open={open} onDismiss={() => setOpen(false)}>
      <Panel className="knowledge-dialog-panel">
        <header className="knowledge-dialog-heading">
          <div><span>常用工作区</span><h2>{group?.title || '选择功能'}</h2></div>
          <button type="button" className="ui-icon-button" data-dialog-focus aria-label="关闭常用工作区" onClick={() => setOpen(false)}><X size={18} aria-hidden="true" /></button>
        </header>
        {modules}
        {!group ? <div className="knowledge-empty"><p>还没有选入工作台的功能。</p><button type="button" className="ui-button" onClick={onCustomize}>选择常用功能</button></div> : <>
          {actions}
          {!project ? <div className="knowledge-empty"><FolderOpen aria-hidden="true" size={23} /><p>选择项目后即可使用{group.title}。</p><Link className="ui-button ui-button-soft" to="/projects">选择项目</Link></div> : <div className="knowledge-dialog-body">
            {hasOpened && groups.map(item => {
              const visible = item.id === currentGroup;
              // Keep visited forms and conversations alive while switching modules.
              // The library reads fresh outputs on return, including newly generated files.
              const tool = visible ? selected : item.pinned.find(option => option.id === lastUsed[item.id]);
              if (!tool || (!visible && item.id === 'results')) return null;
              return <div className="knowledge-body" hidden={!visible} key={item.id} role="region" aria-label={item.title + ' · ' + tool.title}>
                {item.id === 'folders' && <RequirementsTab project={project} workbenchView={tool.view} />}
                {item.id === 'memory' && <Memory workbenchView={tool.view} visible={visible} />}
                {item.id === 'chat' && <Chat workbenchMode={tool.view} visible={visible} onBusyChange={setChatBusy} />}
                {item.id === 'results' && <Results key={tool.id} workbenchFilter={tool.view} />}
              </div>;
            })}
          </div>}
        </>}
      </Panel>
    </DialogLayer>
  </>;
}
