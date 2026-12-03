import DialogLayer from './DialogLayer.jsx';

export default function ConfirmDialog({ open, title, message, onConfirm, onCancel }) {
  if (!open) return null;
  return <DialogLayer label={title || '确认操作'} onDismiss={onCancel}>
    <section className="ui-panel confirm-surface">
      <h2 className="ui-section-title">{title || '确认操作'}</h2><p>{message}</p>
      <div className="ui-actions"><button type="button" className="ui-button" data-dialog-focus onClick={onCancel}>取消</button><button type="button" className="btn-primary" onClick={onConfirm}>确认</button></div>
    </section>
  </DialogLayer>;
}
