export default function EmptyState({ message, action, onAction, icon = 'inbox' }) {
  return <div className="ui-state">
    <span className="ui-state-icon" aria-hidden="true"><span className="mi">{icon}</span></span>
    <p>{message || '暂无数据'}</p>
    {action && onAction && <button type="button" className="ui-button" onClick={onAction}>{action}</button>}
  </div>;
}
