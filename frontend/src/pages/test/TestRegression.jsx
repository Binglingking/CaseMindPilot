import React, { useEffect, useState } from "react";
import { useApp } from "../../context/AppContext.jsx";
import { useRegression } from "../../hooks/useData.js";
import * as atp from "../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

export default function TestRegression() {
  const { currentProject } = useApp();
  const { recommendations, loading, error, recommend } = useRegression();
  const [selected, setSelected] = useState(new Set());
  const [executing, setExecuting] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (currentProject) recommend({ project_id: currentProject });
    setSelected(new Set());
    setMessage("");
  }, [currentProject]);

  const toggle = (caseId) => setSelected(current => {
    const next = new Set(current);
    if (next.has(caseId)) next.delete(caseId); else next.add(caseId);
    return next;
  });

  const toggleAll = () => {
    if (selected.size === recommendations.length) setSelected(new Set());
    else setSelected(new Set(recommendations.map(item => item.case_id)));
  };

  const executeSelected = async () => {
    if (!selected.size) return;
    setExecuting(true);
    setMessage("");
    try {
      const result = await atp.regression.execute({ project_id: currentProject, case_ids: [...selected] });
      setMessage(`已创建回归运行：${result.id}（${result.case_ids.length} 条用例）`);
      setSelected(new Set());
    } catch (e) {
      setMessage(`创建回归运行失败：${e.message || e}`);
    } finally {
      setExecuting(false);
    }
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="auto_fix_high" />;
  if (loading) return <LoadingSpinner />;

  return (
    <>
      <PageHeader title="回归推荐" subtitle="基于优先级、历史失败和执行命中的 AI 推荐用例" actions={<button className="btn-primary" disabled={!selected.size || executing} onClick={executeSelected}>
        <span className="mi" style={{ fontSize: 16, verticalAlign: "-3px", marginRight: 4 }}>play_arrow</span>
        {executing ? "创建中…" : `执行选中 (${selected.size})`}
      </button>} />
      {error && <ErrorMessage message={error} />}
      {message && <div style={{ marginBottom: 12, color: message.includes("失败") ? "var(--c-bad-soft)" : "var(--c-ok)", fontSize: 13 }}>{message}</div>}
      {recommendations.length === 0 ? (
        <EmptyState message="暂无推荐，请先创建用例并执行测试" icon="auto_fix_high" />
      ) : (
        <div className="card ui-legacy-table" role="region" aria-label="数据列表" tabIndex={0} style={{ padding: 0 }}>
          <div className="folder-row head" style={{ gridTemplateColumns: "36px 1fr 100px 200px", padding: "12px 16px" }}>
            <input type="checkbox" checked={selected.size === recommendations.length} onChange={toggleAll} />
            <span>用例</span><span>评分</span><span>理由</span>
          </div>
          {recommendations.map((rec, index) => (
            <label key={rec.case_id || index} className="folder-row" style={{ gridTemplateColumns: "36px 1fr 100px 200px", cursor: "pointer" }}>
              <input type="checkbox" checked={selected.has(rec.case_id)} onChange={() => toggle(rec.case_id)} />
              <span style={{ fontSize: 13, fontWeight: 500 }}>{rec.title}</span>
              <span style={{ fontSize: 12, fontWeight: 700, fontFamily: "'Space Grotesk', monospace", color: rec.score > 50 ? "var(--c-ok)" : rec.score > 20 ? "var(--c-warn)" : "var(--c-primary)" }}>{rec.score}</span>
              <span style={{ fontSize: 12, color: "var(--c-text-3)" }}>{rec.reason}</span>
            </label>
          ))}
        </div>
      )}
    </>
  );
}
