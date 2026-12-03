import { useState } from 'react';
import { ArrowLeftRight } from 'lucide-react';
import { getActiveUiEdition, setUiEdition } from '../uiEdition.js';

export default function EditionSwitch() {
  const [failed, setFailed] = useState(false);
  const edition = getActiveUiEdition();
  const classic = edition === 'classic';
  const current = classic ? '旧版' : '新版';
  const next = classic ? '新版' : '旧版';

  function switchEdition() {
    if (!setUiEdition(classic ? 'aurora' : 'classic')) {
      setFailed(true);
      return;
    }
    window.location.reload();
  }

  return <span className="edition-switch-wrap">
    <button type="button" className="edition-switch" onClick={switchEdition} aria-label={`切换到${next}`} title={`当前为${current}。切换会刷新页面，请先保存未提交的内容。`}>
      <span className="edition-switch-current">{current}</span><ArrowLeftRight size={14} aria-hidden="true" /><span>{next}</span>
    </button>
    {failed && <span role="alert" className="edition-switch-error">浏览器未允许保存界面选择，无法切换。</span>}
  </span>;
}
