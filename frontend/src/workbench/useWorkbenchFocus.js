import { useEffect } from 'react';

export default function useWorkbenchFocus(target, enabled) {
  useEffect(() => {
    if (!enabled) return;
    const frame = requestAnimationFrame(() => target.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [target, enabled]);
}
