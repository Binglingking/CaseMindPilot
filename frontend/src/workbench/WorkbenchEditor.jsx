import { useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, X } from 'lucide-react';
import DialogLayer from '../components/DialogLayer.jsx';
import { Glyph, SearchField } from '../components/Workspace.jsx';
import { KNOWLEDGE_SHORTCUTS, SHORTCUT_BY_ID, SHORTCUT_GROUPS, WIDGETS, WIDGET_BY_ID, WIDGET_SLOTS, widgetAvailable } from './catalog.js';
import { defaultPreferences, moveEntry, moveToolGroup, orderedToolGroups, toggleEntry } from './preferences.js';

function OrderButtons({ item, order, group, onMove }) {
  return <div className="workbench-order-buttons">
    {[[ArrowUp, -1, '上移'], [ArrowDown, 1, '下移']].map(([Icon, direction, label]) => <button
      type="button" key={label} className="ui-button ui-icon-button" aria-label={`${label}${item.title}`}
      disabled={moveEntry(order, item.id, direction, group) === order} onClick={() => onMove(item.id, direction, group)}>
      <Icon size={15} aria-hidden="true" />
    </button>)}
  </div>;
}

function OptionRow({ item, checked, onToggle, hint, children }) {
  return <div className="workbench-option">
    <label>
      <input type="checkbox" checked={checked} onChange={event => onToggle(item.id, event.target.checked)} />
      <Glyph icon={item.icon} tone={item.tone} className="ui-glyph-small" />
      <span><strong>{item.title}</strong><small>{hint || item.description}</small></span>
    </label>
    {children}
  </div>;
}

export default function WorkbenchEditor({ preferences, flags, initialTab, onSave, onClose }) {
  const [draft, setDraft] = useState(preferences);
  const [tab, setTab] = useState(initialTab);
  const [query, setQuery] = useState('');
  const body = useRef(null);
  useEffect(() => { if (body.current) body.current.scrollTop = 0; }, [tab]);
  const select = axis => (id, enabled) => setDraft(value => ({ ...value, [axis]: toggleEntry(value[axis], id, enabled) }));
  const reorder = axis => (id, direction, group) => setDraft(value => ({ ...value, [axis]: moveEntry(value[axis], id, direction, group) }));
  const toolGroups = orderedToolGroups(draft.tools);
  const enabledGroups = toolGroups.filter(group => group.pinned.length).map(group => group.id);
  const library = SHORTCUT_GROUPS.map(group => ({ ...group, items: group.items.filter(item => `${group.title} ${item.title} ${item.description}`.toLowerCase().includes(query.trim().toLowerCase())) })).filter(group => group.items.length);

  function chooseTool(id, enabled) {
    setDraft(value => ({ ...value, tools: toggleEntry(value.tools, id, enabled),
      widgets: enabled ? toggleEntry(value.widgets, 'knowledge', true) : value.widgets }));
  }

  function addKnowledgeShortcuts() {
    setDraft(value => ({ ...value, widgets: toggleEntry(value.widgets, 'shortcuts', true), shortcuts: [...new Set([...value.shortcuts, ...KNOWLEDGE_SHORTCUTS])] }));
  }

  return <DialogLayer label="自定义工作台" onDismiss={onClose}>
    <div className="modal workbench-editor">
      <header className="modal-head workbench-editor-heading">
        <div><h2>自定义工作台</h2><p>选择要显示的模块和快捷操作。设置保存在当前浏览器。</p></div>
        <button className="icon-btn modal-close" type="button" data-dialog-focus aria-label="关闭工作台设置" onClick={onClose}><X size={19} /></button>
      </header>
      <div className="ui-tab-strip workbench-editor-tabs" aria-label="设置类别" role="group">
        <button type="button" aria-pressed={tab === 'tools'} onClick={() => setTab('tools')}>常用功能</button>
        <button type="button" aria-pressed={tab === 'widgets'} onClick={() => setTab('widgets')}>工作台模块</button>
        <button type="button" aria-pressed={tab === 'shortcuts'} onClick={() => setTab('shortcuts')}>快捷操作</button>
      </div>
      <div ref={body} className="modal-body workbench-editor-body">
        {tab === 'tools' ? <>
          <p className="ui-note">勾选要放在工作台里的功能。用箭头调整模块和功能顺序，排在最前的功能会在打开工作台时显示。</p>
          {!draft.widgets.includes('knowledge') && <div className="ui-notice"><span>常用工作区已隐藏。</span><button type="button" className="btn-sm" onClick={() => select('widgets')('knowledge', true)}>显示工作区</button></div>}
          {toolGroups.map(group => {
            const selected = group.pinned;
            const ordered = [...selected, ...group.tools.filter(tool => !draft.tools.includes(tool.id))];
            const inGroup = id => group.tools.some(tool => tool.id === id);
            return <section key={group.id} className="workbench-option-section knowledge-options">
              <div className="knowledge-option-heading"><h3><group.icon size={16} aria-hidden="true" />{group.title}</h3>
                {selected.length > 0 && <OrderButtons item={group} order={enabledGroups} onMove={(id, direction) => setDraft(value => ({ ...value, tools: moveToolGroup(value.tools, id, direction) }))} />}
              </div>
              {ordered.map(tool => <div className="workbench-option" key={tool.id}>
                <label><input type="checkbox" checked={draft.tools.includes(tool.id)} onChange={e => chooseTool(tool.id, e.target.checked)} />{tool.title}</label>
                {draft.tools.includes(tool.id) && <OrderButtons item={tool} order={draft.tools} group={inGroup} onMove={reorder('tools')} />}
              </div>)}
            </section>;
          })}
        </> : tab === 'widgets' ? <>
          <p className="ui-note">勾选后显示。用箭头调整模块在同一区域内的顺序。</p>
          {WIDGET_SLOTS.map(slot => {
            const group = id => WIDGET_BY_ID.get(id)?.slot === slot.id;
            const options = [...draft.widgets.filter(group).map(id => WIDGET_BY_ID.get(id)), ...WIDGETS.filter(item => item.slot === slot.id && !draft.widgets.includes(item.id))];
            return <section key={slot.id} className="workbench-option-section">
              <h3>{slot.title}</h3>
              {options.map(item => <OptionRow key={item.id} item={item} checked={draft.widgets.includes(item.id)} onToggle={select('widgets')} hint={widgetAvailable(item, flags) ? null : '所需功能当前未启用，开启后按此选择显示'}>
                {draft.widgets.includes(item.id) && <OrderButtons item={item} order={draft.widgets} group={group} onMove={reorder('widgets')} />}
              </OptionRow>)}
            </section>;
          })}
        </> : <>
          <p className="ui-note">快捷操作仅打开对应页面或表单。开启欢迎区时，排在前两项的操作会放到欢迎区。</p>
          <div className="workbench-recommendation">
            <div><strong>推荐组合：从文档到用例</strong><small>上传文档、构建记忆、AI 生成用例、查看产出。加入时保留现已选择的操作。</small></div>
            <button className="btn-sm" type="button" onClick={addKnowledgeShortcuts} disabled={draft.widgets.includes('shortcuts') && KNOWLEDGE_SHORTCUTS.every(id => draft.shortcuts.includes(id))}>加入推荐组合</button>
          </div>
          {!draft.widgets.includes('shortcuts') && <div className="ui-notice"><span>快捷操作模块当前隐藏。</span><button className="btn-sm" type="button" onClick={() => select('widgets')('shortcuts', true)}>显示快捷操作模块</button></div>}
          <details className="workbench-selected-order">
            <summary>调整已选顺序 <span className="ui-note">{draft.shortcuts.length} 项</span></summary>
            {!draft.shortcuts.length && <p className="ui-note">还未选择操作，可从下方挑选。</p>}
            {draft.shortcuts.map(id => {
              const item = SHORTCUT_BY_ID.get(id);
              return <div className="workbench-option workbench-selected" key={id}><strong>{item.title}</strong><OrderButtons item={item} order={draft.shortcuts} onMove={reorder('shortcuts')} /></div>;
            })}
          </details>
          <div className="workbench-library-heading"><h3>快捷操作库</h3><SearchField value={query} onChange={setQuery} placeholder="搜索快捷操作…" /></div>
          {!library.length && <p className="ui-note">没有匹配的快捷操作。</p>}
          {library.map(group => <section key={group.title} className="workbench-option-section">
            <h3>{group.title}</h3>
            {group.items.map(item => <OptionRow key={item.id} item={item} checked={draft.shortcuts.includes(item.id)} onToggle={select('shortcuts')} />)}
          </section>)}
        </>}
      </div>
      <footer className="modal-foot workbench-editor-footer">
        <button type="button" className="ui-button" onClick={() => setDraft(defaultPreferences())}>恢复默认</button>
        <div className="ui-actions"><button type="button" className="ui-button" onClick={onClose}>取消</button><button type="button" className="btn-primary" onClick={() => onSave(draft)}>保存布局</button></div>
      </footer>
    </div>
  </DialogLayer>;
}
