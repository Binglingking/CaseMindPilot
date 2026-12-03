import React from "react";
import { useApp } from "../../context/AppContext.jsx";
import { useAssets } from "../../hooks/useData.js";
import PageHeader from "../../components/PageHeader.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

export default function TestAssets() {
  const { currentProject } = useApp();
  const { assets, loading, error, refresh, promote } = useAssets(currentProject);

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="inventory_2" />;
  if (loading) return <LoadingSpinner />;

  return (
    <>
      <PageHeader title="资产库" subtitle="已验证的测试用例，可复用资产" />
      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {assets.length === 0 ? (
        <EmptyState message="暂无已验证资产" icon="inventory_2" />
      ) : (
        <div className="card ui-legacy-table" role="region" aria-label="数据列表" tabIndex={0} style={{ padding: 0 }}>
          <div className="folder-row head" style={{ gridTemplateColumns: "1fr 100px 80px 80px", padding: "12px 16px" }}>
            <span>标题</span><span>类型</span><span>命中</span><span>操作</span>
          </div>
          {assets.map(asset => (
            <div key={asset.id} className="folder-row" style={{ gridTemplateColumns: "1fr 100px 80px 80px" }}>
              <span style={{ fontSize: "13px", fontWeight: 500 }}>{asset.title}</span>
              <span style={{ fontSize: "12px", color: "var(--c-text-3)", fontFamily: "'Space Grotesk', monospace" }}>{asset.case_type}</span>
              <span style={{ fontSize: "12px", color: "var(--c-primary)", fontFamily: "'Space Grotesk', monospace" }}>{asset.hit_count}</span>
              <button className="btn-sm" style={{ fontSize: "11px", padding: "3px 8px" }} onClick={() => promote({ case_id: asset.id })}>提升</button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
