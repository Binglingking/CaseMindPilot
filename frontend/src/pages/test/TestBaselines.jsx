import React, { useEffect, useRef, useState } from "react";
import { useApp } from "../../context/AppContext.jsx";
import { useTestCases, useVisualBaselines } from "../../hooks/useData.js";
import * as atp from "../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";

export default function TestBaselines() {
  const { currentProject } = useApp();
  const { cases } = useTestCases(currentProject);
  const { baselines, loading, error, refresh, create, approve } = useVisualBaselines();
  const [selectedCase, setSelectedCase] = useState("");
  const [stepNo, setStepNo] = useState(1);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");
  const fileRef = useRef(null);

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="imagesmode" />;
  if (loading && !baselines.length) return <LoadingSpinner />;

  // 修复清单#9：真实截图上传——此前「添加基线」只能建空 image_path 的占位行
  const handleAdd = async () => {
    if (!selectedCase) return;
    setUploadMsg("");
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setUploadMsg("请先选择基线截图（png/jpg/webp）。");
      return;
    }
    setUploading(true);
    try {
      await atp.visualBaselines.upload(selectedCase, stepNo, file, "视觉基线");
      setUploadMsg("");
      if (fileRef.current) fileRef.current.value = "";
      refresh();
    } catch (e) {
      setUploadMsg(`上传失败：${e.message || e}`);
    }
    setUploading(false);
  };

  return (
    <>
      <PageHeader
        title="视觉基线"
        subtitle="管理视觉回归测试基线"
        actions={
          <div style={{ display: "flex", gap: "10px", alignItems: "center" }}>
            <select
              value={selectedCase}
              onChange={e => setSelectedCase(e.target.value)}
              style={{ background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "6px 12px", borderRadius: "10px", fontSize: "13px", outline: "none" }}
            >
              <option value="">-- 选择用例 --</option>
              {cases.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
            </select>
            <input type="number" min={1} value={stepNo} onChange={e => setStepNo(parseInt(e.target.value, 10) || 1)} title="步骤号"
              style={{ width: "60px", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "6px 10px", borderRadius: "10px", fontSize: "13px", outline: "none" }} />
            <input ref={fileRef} type="file" accept=".png,.jpg,.jpeg,.webp" title="选择基线截图"
              style={{ fontSize: "12px", color: "var(--c-text-3)", maxWidth: "220px" }} />
            <button className="btn-primary" onClick={handleAdd} disabled={!selectedCase || uploading}>
              <span className="mi" style={{ fontSize: "16px", verticalAlign: "-3px", marginRight: "4px" }}>upload</span>
              {uploading ? "上传中..." : "上传基线"}
            </button>
          </div>
        }
      />
      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {uploadMsg && (
        <div style={{ fontSize: "12px", padding: "8px 12px", borderRadius: "6px", marginBottom: "12px", background: "rgba(220,38,38,0.1)", color: "var(--c-bad-soft)" }}>
          {uploadMsg}
        </div>
      )}
      {baselines.length === 0 ? (
        <EmptyState message="暂无视觉基线，选择用例并上传截图创建" icon="imagesmode" />
      ) : (
        <div className="card ui-legacy-table" role="region" aria-label="数据列表" tabIndex={0} style={{ padding: 0 }}>
          <div className="folder-row head" style={{ gridTemplateColumns: "1fr 60px 60px 90px 100px 110px", padding: "12px 16px" }}>
            <span>用例</span><span>步骤</span><span>版本</span><span>状态</span><span>截图</span><span>操作</span>
          </div>
          {baselines.map(bl => (
            <div key={bl.id} className="folder-row" style={{ gridTemplateColumns: "1fr 60px 60px 90px 100px 110px" }}>
              <span style={{ fontSize: "12px", color: "var(--c-text-2)" }}>{bl.case_id?.slice(0, 12)}...</span>
              <span style={{ fontSize: "12px", fontFamily: "'Space Grotesk', monospace", color: "var(--c-text-3)" }}>#{bl.step_no}</span>
              <span style={{ fontSize: "12px", fontFamily: "'Space Grotesk', monospace", color: "var(--c-text-3)" }}>v{bl.version}</span>
              <StatusBadge status={bl.approved ? "APPROVED" : "PENDING"} />
              <span style={{ fontSize: "12px" }}>
                {bl.image_path ? (
                  <a href={atp.visualBaselines.imageUrl(bl.id)} target="_blank" rel="noreferrer" style={{ color: "var(--c-primary)" }}>查看</a>
                ) : (
                  <span style={{ color: "var(--c-text-4)" }}>未上传</span>
                )}
              </span>
              <span>
                {!bl.approved && (
                  <button className="btn-sm" style={{ fontSize: "11px", padding: "3px 8px", color: "var(--c-ok)", borderColor: "rgba(var(--c-ok-rgb),0.3)" }} onClick={() => approve(bl.id)}>审核通过</button>
                )}
              </span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
