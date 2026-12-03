import { useEffect, useState } from 'react';

export default function useWorkbenchSource(project, enabled, fetchValue) {
  const [state, setState] = useState({ project: '', data: null, error: '', pending: true });
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!project || !enabled) return;
    let active = true;
    setState({ project, data: null, error: '', pending: true });
    fetchValue(project).then(data => {
      if (active) setState({ project, data, error: '', pending: false });
    }).catch(error => {
      if (active) setState({ project, data: null, error: error.message || '读取失败', pending: false });
    });
    return () => { active = false; };
  }, [project, enabled, fetchValue, revision]);

  const current = enabled && project && state.project === project ? state : null;
  return {
    data: current?.data ?? null,
    error: current?.error ?? '',
    loading: Boolean(project && enabled && (current?.pending ?? true)),
    retry: () => setRevision(value => value + 1),
  };
}
