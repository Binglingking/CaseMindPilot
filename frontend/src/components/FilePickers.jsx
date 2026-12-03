// bug单#30：文件引用下拉（自用例评审 #12验收③ 推广到生成类模式）。
// 纯渲染组件：候选/选中/开关状态全部由调用方持有，本组件只负责展示与回调。
// 选中判定沿用 mention 的 JSON.stringify 比较口径（与 @ 引用去重逻辑一致）。

const overlayStyle = { position: 'fixed', inset: 0, zIndex: 19 };
const panelStyle = {
  position: 'absolute', left: 0, bottom: 'calc(100% + 6px)',
  width: 300, maxHeight: 280, overflow: 'auto',
  background: 'rgba(var(--c-card-rgb),0.98)',
  border: '1px solid rgba(var(--c-primary-rgb),0.3)',
  borderRadius: 10, padding: 6,
  boxShadow: '0 8px 32px rgba(var(--c-shadow-rgb),0.4)',
  zIndex: 21,
};
const itemStyle = (checked) => ({
  display: 'flex', alignItems: 'center', gap: 8,
  padding: '7px 10px', borderRadius: 6, cursor: 'pointer',
  background: checked ? 'rgba(var(--c-primary-rgb),0.1)' : 'transparent',
  fontSize: 13, color: 'var(--c-text)',
});

export default function FilePickers({
  groups,       // [{ key, label, icon, color }]（顺序即展示顺序）
  sources,      // { [groupKey]: [{ key, label, mention }] }
  picks,        // { [groupKey]: [mention, ...] }
  onToggle,     // (groupKey, item) => void
  onClearGroup, // (groupKey) => void
  openKey,      // string | null
  onOpenChange, // (groupKey | null) => void
  busy,         // bool：置灰按钮
  hint,         // string | null：下拉行尾提示语
}) {
  return (
    <div className="chat-file-pickers" style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10, position: 'relative' }}>
      {(groups || []).map(g => {
        const picked = picks?.[g.key] || [];
        const candidates = sources?.[g.key] || [];
        const open = openKey === g.key;
        return (
          <div key={g.key} className="chat-file-picker" style={{ position: 'relative' }} onKeyDown={event => {
            if (event.key !== 'Escape' || !open) return;
            event.preventDefault();
            onOpenChange(null);
            event.currentTarget.querySelector('button')?.focus();
          }}>
            <button
              type="button"
              className="ghost"
              disabled={busy}
              aria-expanded={open}
              onClick={() => onOpenChange(open ? null : g.key)}
              style={{
                padding: '4px 12px', fontSize: 12,
                borderColor: picked.length > 0 ? g.color : 'var(--c-border)',
                color: picked.length > 0 ? g.color : 'var(--c-text-3)',
                background: picked.length > 0 ? `rgba(var(--c-primary-rgb),0.08)` : 'transparent',
              }}
            >
              <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>{g.icon}</span>
              {g.label}{picked.length > 0 ? ` (${picked.length})` : ''}
              <span className="mi" aria-hidden="true" style={{ fontSize: 14, verticalAlign: -2, marginLeft: 4 }}>
                {open ? 'expand_less' : 'expand_more'}
              </span>
            </button>
            {open && (
              <>
                {/* 点击面板外区域关闭 */}
                <div style={overlayStyle} onClick={() => onOpenChange(null)} />
                <div className="chat-file-menu" style={panelStyle}>
                  {candidates.length === 0 && (
                    <div className="muted" style={{ padding: '8px 10px', fontSize: 12 }}>
                      暂无可选文件
                    </div>
                  )}
                  {candidates.map(item => {
                    const checked = (picked.some(m => JSON.stringify(m) === JSON.stringify(item.mention)));
                    return (
                      <label key={item.key} style={itemStyle(checked)}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => onToggle(g.key, item)}
                          style={{ accentColor: g.color, margin: 0 }}
                        />
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {item.label}
                        </span>
                      </label>
                    );
                  })}
                  {picked.length > 0 && (
                    <div style={{ borderTop: '1px solid var(--c-border-soft)', marginTop: 4, paddingTop: 4 }}>
                      <button
                        type="button"
                        className="ghost"
                        style={{ width: '100%', padding: '4px 10px', fontSize: 11, color: 'var(--c-text-3)' }}
                        onClick={() => onClearGroup(g.key)}
                      >
                        清空该组选择
                      </button>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        );
      })}
      {hint && (
        <span className="muted" style={{ fontSize: 11, alignSelf: 'center' }}>
          {hint}
        </span>
      )}
    </div>
  );
}
