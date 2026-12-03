import React, { useEffect, useState } from 'react';
import { parseForest, serializeForest } from '../utils/xmindTree.js';

/**
 * XMind 思维导图树形编辑器（bug单#16 在线编辑）。
 * 受控组件：父级持有初始 markdown，本组件每次改动回调 onChange(最新 markdown)。
 * 保存策略由父级决定（另存为新文件，原文件不动），因此删除节点无需二次确认。
 *
 * 交互：
 *  - 单击选中节点；双击节点名改名（Enter 确认 / Esc 取消）
 *  - 工具栏：加子节点 / 加同级 / 上移 / 下移 / 升级 / 降级 / 删除
 *  - 拖拽节点到目标节点上 → 变为目标节点的最后一个子节点（不可拖入自己的后代）
 */

let _idSeq = 0;

function withIds(roots) {
  return (roots || []).map(n => ({
    id: String(++_idSeq),
    name: n.name,
    children: withIds(n.children || []),
  }));
}

// 深拷贝（保留 id）
function cloneForest(roots) {
  return roots.map(n => ({ ...n, children: cloneForest(n.children || []) }));
}

function findLoc(roots, id) {
  for (let i = 0; i < roots.length; i++) {
    if (roots[i].id === id) return { node: roots[i], list: roots, index: i, parentNode: null };
  }
  for (const r of roots) {
    const res = findLoc(r.children || [], id);
    if (res) return { ...res, parentNode: r };
  }
  return null;
}

function subtreeContains(node, id) {
  if (node.id === id) return true;
  return (node.children || []).some(c => subtreeContains(c, id));
}

const BTN = { padding: '3px 10px', fontSize: 12 };

function EditableNode({ node, depth, expanded, toggle, selectedId, onSelect, renamingId, setRenamingId,
                        commitRename, dropTargetId, setDropTargetId, dragId, setDragId, onDropMove }) {
  const hasChildren = node.children && node.children.length > 0;
  const open = expanded.has(node.id);
  const selected = selectedId === node.id;
  const dropping = dropTargetId === node.id;

  return (
    <li style={{ listStyle: 'none' }}>
      <div
        draggable
        onDragStart={e => { e.dataTransfer.effectAllowed = 'move'; setDragId(node.id); }}
        onDragEnd={() => { setDragId(null); setDropTargetId(null); }}
        onDragOver={e => { e.preventDefault(); setDropTargetId(node.id); }}
        onDragLeave={() => setDropTargetId(prev => (prev === node.id ? null : prev))}
        onDrop={e => { e.preventDefault(); e.stopPropagation(); setDropTargetId(null); onDropMove(dragId, node.id); setDragId(null); }}
        onClick={() => onSelect(node.id)}
        onDoubleClick={() => setRenamingId(node.id)}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 4,
          padding: '2px 8px', borderRadius: 6, cursor: 'pointer',
          marginLeft: depth * 18,
          background: selected ? 'rgba(var(--c-primary-rgb),0.14)'
            : dropping ? 'rgba(var(--c-warn-rgb),0.16)' : 'transparent',
          border: `1px solid ${dropping ? 'rgba(var(--c-warn-rgb),0.5)' : 'transparent'}`,
          opacity: dragId === node.id ? 0.4 : 1,
          maxWidth: '100%',
        }}
      >
        <span
          className="mi"
          onClick={e => { if (hasChildren) { e.stopPropagation(); toggle(node.id); } }}
          style={{ fontSize: 14, color: hasChildren ? 'var(--c-primary)' : 'var(--c-placeholder)',
                   transition: 'transform 160ms ease', transform: open && hasChildren ? 'rotate(0deg)' : 'rotate(-90deg)' }}
        >
          {hasChildren ? 'expand_more' : 'circle'}
        </span>
        {renamingId === node.id ? (
          <input
            autoFocus
            defaultValue={node.name}
            onClick={e => e.stopPropagation()}
            onBlur={e => commitRename(node.id, e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') commitRename(node.id, e.currentTarget.value);
              if (e.key === 'Escape') setRenamingId(null);
            }}
            style={{
              padding: '2px 8px', borderRadius: 6, minWidth: 160, maxWidth: 320,
              border: '1px solid var(--c-primary)', outline: 'none',
              background: 'rgba(var(--c-input-rgb),0.85)', color: 'var(--c-text)', fontSize: 13,
            }}
          />
        ) : (
          <span style={{
            fontSize: 13,
            fontWeight: depth === 0 ? 600 : 500,
            color: depth === 0 ? 'var(--c-text)' : depth === 1 ? 'var(--c-primary-bright)' : 'var(--c-text-2)',
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>{node.name}</span>
        )}
        {hasChildren && (
          <span className="muted mono" style={{ fontSize: 10, opacity: 0.7 }}>({node.children.length})</span>
        )}
      </div>
      {hasChildren && open && (
        <ul style={{ margin: 0, padding: 0 }}>
          {node.children.map(c => (
            <EditableNode
              key={c.id} node={c} depth={depth + 1}
              expanded={expanded} toggle={toggle}
              selectedId={selectedId} onSelect={onSelect}
              renamingId={renamingId} setRenamingId={setRenamingId} commitRename={commitRename}
              dropTargetId={dropTargetId} setDropTargetId={setDropTargetId}
              dragId={dragId} setDragId={setDragId} onDropMove={onDropMove}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export default function XMindTreeEditor({ markdown, onChange }) {
  // 初始树只解析一次：roots 与 expanded 的初始 id 必须来自同一份 withIds 结果
  const [initial] = useState(() => withIds(parseForest(markdown || '')));
  const [roots, setRoots] = useState(initial);
  const [expanded, setExpanded] = useState(() => {
    const s = new Set();
    (function walk(list, depth) {
      list.forEach(n => { if (depth < 2) s.add(n.id); walk(n.children || [], depth + 1); });
    })(initial, 0);
    return s;
  });
  const [selectedId, setSelectedId] = useState(null);
  const [renamingId, setRenamingId] = useState(null);
  const [dragId, setDragId] = useState(null);
  const [dropTargetId, setDropTargetId] = useState(null);

  // 外部 markdown 变化（进入编辑模式 / 换源文件）时重建树
  useEffect(() => {
    setRoots(withIds(parseForest(markdown || '')));
    setSelectedId(null);
    setRenamingId(null);
  }, [markdown]);

  function commit(newRoots, selectId = null) {
    setRoots(newRoots);
    if (selectId) setSelectedId(selectId);
    onChange(serializeForest(newRoots));
  }

  const toggle = id => setExpanded(prev => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  function commitRename(id, value) {
    setRenamingId(null);
    const name = String(value || '').trim();
    if (!name) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, id);
    if (loc) loc.node.name = name;
    commit(next, id);
  }

  function addChild() {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc) return;
    const node = { id: String(++_idSeq), name: '新节点', children: [] };
    loc.node.children.push(node);
    setExpanded(prev => new Set(prev).add(selectedId));
    commit(next, node.id);
    setRenamingId(node.id);
  }

  function addSibling() {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc) return;
    const node = { id: String(++_idSeq), name: '新节点', children: [] };
    loc.list.splice(loc.index + 1, 0, node);
    commit(next, node.id);
    setRenamingId(node.id);
  }

  function removeNode() {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc) return;
    loc.list.splice(loc.index, 1);
    setSelectedId(null);
    commit(next);
  }

  function moveStep(d) {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc) return;
    const j = loc.index + d;
    if (j < 0 || j >= loc.list.length) return;
    [loc.list[loc.index], loc.list[j]] = [loc.list[j], loc.list[loc.index]];
    commit(next, selectedId);
  }

  function promote() {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc || !loc.parentNode) return;  // 顶层节点不可再升级
    const grand = findLoc(next, loc.parentNode.id);
    const [node] = loc.list.splice(loc.index, 1);
    grand.list.splice(grand.index + 1, 0, node);
    commit(next, node.id);
  }

  function demote() {
    if (!selectedId) return;
    const next = cloneForest(roots);
    const loc = findLoc(next, selectedId);
    if (!loc || loc.index === 0) return;  // 无前兄弟时不可降级
    const prevSibling = loc.list[loc.index - 1];
    const [node] = loc.list.splice(loc.index, 1);
    prevSibling.children.push(node);
    setExpanded(prev => new Set(prev).add(prevSibling.id));
    commit(next, node.id);
  }

  function onDropMove(draggedId, targetId) {
    if (!draggedId || !targetId || draggedId === targetId) return;
    const next = cloneForest(roots);
    const target = findLoc(next, targetId);
    if (!target || subtreeContains(target.node, draggedId)) return;  // 不能拖进自己的后代
    const src = findLoc(next, draggedId);
    if (!src) return;
    const [node] = src.list.splice(src.index, 1);
    target.node.children.push(node);
    setExpanded(prev => new Set(prev).add(targetId));
    commit(next, node.id);
  }

  function expandAll() {
    const s = new Set();
    (function walk(list) { list.forEach(n => { s.add(n.id); walk(n.children || []); }); })(roots);
    setExpanded(s);
  }

  const hasSel = !!selectedId;

  return (
    <div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10, alignItems: 'center' }}>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={addChild}>
          <span className="mi" style={{ fontSize: 13, verticalAlign: -2, marginRight: 3 }}>add</span>子节点
        </button>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={addSibling}>同级节点</button>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={() => moveStep(-1)}>
          <span className="mi" style={{ fontSize: 13, verticalAlign: -2 }}>arrow_upward</span>
        </button>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={() => moveStep(1)}>
          <span className="mi" style={{ fontSize: 13, verticalAlign: -2 }}>arrow_downward</span>
        </button>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={promote} title="升为上一级的同级">升级</button>
        <button className="ghost" style={BTN} disabled={!hasSel} onClick={demote} title="降为前一个同级的子节点">降级</button>
        <button className="ghost" style={{ ...BTN, color: 'var(--c-bad-soft)' }} disabled={!hasSel} onClick={removeNode}>删除</button>
        <button className="ghost" style={BTN} onClick={expandAll}>全部展开</button>
      </div>
      <div className="muted" style={{ fontSize: 11.5, marginBottom: 8 }}>
        单击选中 · 双击改名 · 拖拽节点到目标上使其成为子节点
      </div>
      {roots.length === 0 ? (
        <div className="muted" style={{ padding: 24, textAlign: 'center' }}>暂无节点</div>
      ) : (
        <div className="tree">
          <ul style={{ margin: 0, padding: 0 }}>
            {roots.map(r => (
              <EditableNode
                key={r.id} node={r} depth={0}
                expanded={expanded} toggle={toggle}
                selectedId={selectedId} onSelect={setSelectedId}
                renamingId={renamingId} setRenamingId={setRenamingId} commitRename={commitRename}
                dropTargetId={dropTargetId} setDropTargetId={setDropTargetId}
                dragId={dragId} setDragId={setDragId} onDropMove={onDropMove}
              />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}