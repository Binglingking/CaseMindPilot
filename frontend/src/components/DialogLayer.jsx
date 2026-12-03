import { useEffect, useRef } from 'react';

export default function DialogLayer({ label, onDismiss, children, className = '', open = true }) {
  const ref = useRef(null);
  const backdrop = useRef(false);
  const opener = useRef(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      opener.current = dialog.ownerDocument.activeElement;
      dialog.showModal();
      dialog.querySelector('[data-dialog-focus]')?.focus({ preventScroll: true });
    } else if (!open && dialog.open) {
      dialog.close();
      if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
      opener.current = null;
    }
  }, [open]);

  useEffect(() => {
    const dialog = ref.current;
    return () => {
      if (dialog?.open) dialog.close();
      if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className={`dialog-layer ${className}`}
      aria-label={label}
      onCancel={(event) => { event.preventDefault(); event.stopPropagation(); onDismiss?.(); }}
      onPointerDown={(event) => { backdrop.current = event.target === event.currentTarget; }}
      onClick={(event) => {
        if (backdrop.current && event.target === event.currentTarget) onDismiss?.();
        backdrop.current = false;
      }}
    >
      {children}
    </dialog>
  );
}
