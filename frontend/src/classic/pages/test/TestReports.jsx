import React, { useEffect, useState } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import { useReports } from "../../../hooks/useData.js";
import * as atp from "../../../api/atp.js";
import { artifactUrl } from "../../../config.js";
import PageHeader from "../../components/PageHeader.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";

// 指标中文化 + 分组：原来直接把 metrics 的英文 key 平铺成一堆小卡片，
// 既看不懂（root_cause_categ 还被截断）也没层级。
const METRIC_LABELS = {
  pass_rate: "通过率",
  failed_count: "失败数",
  skipped_count: "未执行数",
  bug_count: "Bug 总数",
  open_bug_count: "未关闭 Bug",
  closed_bug_count: "已关闭 Bug",
  cluster_count: "Bug 聚类数",
  avg_duration_ms: "平均耗时",
  mapping_rate: "自动化覆盖率",
  root_cause_category: "根因分类",
  root_cause_confidence: "根因置信度",
  total: "用例总数",
  passed: "通过数",
  failed: "失败数",
  skipped: "未执行数",
  run_count: "轮次",
};
const PERCENT_KEYS = new Set(["pass_rate", "mapping_rate"]);
const MS_KEYS = new Set(["avg_duration_ms"]);

function metricText(key, value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value !== "number") return String(value);
  if (PERCENT_KEYS.has(key)) return `${value % 1 === 0 ? value : value.toFixed(1)}%`;
  if (MS_KEYS.has(key)) return value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${value}ms`;
  return value % 1 === 0 ? String(value) : value.toFixed(1);
}

/** 一张指标卡：中文标签在上、数值在下（原先是反的且无中文）。 */
function MetricCard({ metricKey, value, tone }) {
  const label = METRIC_LABELS[metricKey] || metricKey;
  const color = tone === "bad" ? "var(--c-bad-soft)"
    : tone === "ok" ? "var(--c-ok)"
    : tone === "muted" ? "var(--c-text-3)" : "var(--c-primary)";
  return (
    <div style={{ padding: "10px 12px", background: "rgba(var(--c-deep-rgb),0.4)",
                  border: "1px solid var(--c-border-soft)", borderRadius: 10, minWidth: 0 }}>
      <div style={{ fontSize: 20, fontWeight: 700, fontFamily: "'Space Grotesk', monospace",
                    color, lineHeight: 1.2, overflow: "hidden", textOverflow: "ellipsis",
                    whiteSpace: "nowrap" }} title={metricText(metricKey, value)}>
        {metricText(metricKey, value)}
      </div>
      <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>{label}</div>
    </div>
  );
}

/** 单个步骤的明细行：状态 + 耗时 + 说明 + 截图（失败步的截图直接内嵌）。 */
function StepRow({ step, index }) {
  const shot = artifactUrl(step.screenshot);
  const [zoom, setZoom] = useState(false);
  const request = step.request_summary;
  const response = step.response_summary;
  return (
    <div style={{ borderTop: "1px dashed var(--c-border-soft)", padding: "9px 0" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{ fontSize: 12, color: "var(--c-text-4)", fontFamily: "monospace",
                       minWidth: 18 }}>{step.step_no || index + 1}</span>
        <span style={{ fontSize: 12.5, fontWeight: 600 }}>
          {step.action || step.method || ""}
        </span>
        <StatusBadge status={step.status} />
        <span className="muted" style={{ fontSize: 11 }}>{step.duration_ms || 0}ms</span>
      </div>

      {step.detail && (
        <div className="muted" style={{ fontSize: 12, marginTop: 4, paddingLeft: 26 }}>
          {step.detail}
        </div>
      )}
      {step.error && (
        <div style={{ fontSize: 12, marginTop: 4, paddingLeft: 26, color: "var(--c-bad-soft)",
                      wordBreak: "break-word" }}>
          {step.error}
        </div>
      )}

      {request && (
        <div style={{ marginTop: 6, marginLeft: 26 }}>
          <div className="muted" style={{ fontSize: 11, marginBottom: 3 }}>
            请求 · {request.method} {request.path}
          </div>
          <pre className="code" style={{ margin: 0, fontSize: 11, maxHeight: 150, overflow: "auto" }}>
{`headers: ${JSON.stringify(request.headers || {}, null, 2)}
body: ${JSON.stringify(request.body ?? null, null, 2)}`}
          </pre>
        </div>
      )}
      {response && (
        <div style={{ marginTop: 6, marginLeft: 26 }}>
          <div className="muted" style={{ fontSize: 11, marginBottom: 3 }}>
            响应 · HTTP {response.status}（{response.duration_ms || 0}ms）
          </div>
          <pre className="code" style={{ margin: 0, fontSize: 11, maxHeight: 150, overflow: "auto" }}>
{String(response.body || "").slice(0, 600)}
          </pre>
        </div>
      )}

      {shot && (
        <div style={{ marginTop: 8, marginLeft: 26 }}>
          <img src={shot} alt={`第 ${step.step_no || index + 1} 步截图`}
               loading="lazy"
               onClick={() => setZoom(true)}
               style={{ display: "block", width: zoom ? "100%" : 420, height: "auto",
                        maxWidth: "100%", cursor: "zoom-in",
                        border: "1px solid var(--c-border)", borderRadius: 8,
                        background: "var(--c-deep-rgb)" }} />
          <div className="muted" style={{ fontSize: 11, marginTop: 3 }}>
            点击可放大 · <a href={shot} target="_blank" rel="noreferrer">新窗口打开</a>
          </div>
          {zoom && (
            <div onClick={() => setZoom(false)}
                 style={{ position: "fixed", inset: 0, zIndex: 500, cursor: "zoom-out",
                          background: "rgba(var(--c-shadow-rgb),0.85)", display: "grid",
                          placeItems: "center", padding: 24 }}>
              <img src={shot} alt={`第 ${step.step_no || index + 1} 步截图（放大）`}
                   style={{ maxWidth: "96vw", maxHeight: "92vh", borderRadius: 10 }} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** 单个用例的执行结果块。 */
function CaseResult({ result }) {
  const steps = result.step_results || [];
  const shots = steps.filter((s) => s.screenshot).length;
  return (
    <div style={{ border: "1px solid var(--c-border-soft)", borderRadius: 12,
                  padding: "12px 14px", marginBottom: 12, background: "rgba(var(--c-card-rgb),0.35)" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap",
                    marginBottom: steps.length ? 6 : 0 }}>
        <StatusBadge status={result.status} />
        <span className="mono" style={{ fontSize: 12 }}>{String(result.case_id || "").slice(0, 12)}</span>
        <span className="muted" style={{ fontSize: 11 }}>{result.duration_ms || 0}ms</span>
        <span className="muted" style={{ fontSize: 11 }}>
          {steps.length} 步{shots ? ` · ${shots} 张截图` : ""}
        </span>
      </div>
      {steps.map((step, index) => <StepRow key={index} step={step} index={index} />)}
      {!steps.length && (
        <div className="muted" style={{ fontSize: 12 }}>这条用例没有步骤明细（可能是仅人工或直接跳过）。</div>
      )}
    </div>
  );
}

export default function TestReports() {
  const { currentProject } = useApp();
  const { reports, loading, error, refresh, get } = useReports(currentProject);
  const [selectedReport, setSelectedReport] = useState(null);
  const [detailError, setDetailError] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [finalReports, setFinalReports] = useState([]);
  const [finalVersion, setFinalVersion] = useState("");
  const [finalLoading, setFinalLoading] = useState(false);
  const [finalMessage, setFinalMessage] = useState("");
  const [signingReport, setSigningReport] = useState(null);
  const [conclusion, setConclusion] = useState("CONDITIONAL");
  const [signNote, setSignNote] = useState("");
  const [signedBy, setSignedBy] = useState("");
  const [artifactError, setArtifactError] = useState("");
  const [artifactPreview, setArtifactPreview] = useState(null);
  // 报告详情浮窗内嵌的「逐步明细」：WebUI 附失败步截图、API 附完整请求参数
  const [stepResults, setStepResults] = useState([]);

  const refreshFinalReports = async () => {
    if (!currentProject) return;
    try {
      setFinalReports(await atp.finalReports.list(currentProject));
    } catch {
      setFinalReports([]);
    }
  };

  useEffect(() => { refreshFinalReports(); }, [currentProject]);

  const handleView = async (reportId) => {
    setDetailError(null);
    setStepResults([]);
    setDetailLoading(true);
    try {
      const report = await get(reportId);
      setSelectedReport(report);
      // 有 run 归属时同时取逐步结果：浮窗里直接渲染步骤图与参数
      if (report?.run_id) {
        try {
          const results = await atp.testRuns.results(report.run_id);
          setStepResults(results || []);
        } catch { setStepResults([]); }
      }
    } catch (err) {
      setDetailError(err.message || "加载报告详情失败");
    } finally {
      setDetailLoading(false);
    }
  };

  const generateFinal = async () => {
    setFinalLoading(true);
    setFinalMessage("");
    try {
      const result = await atp.finalReports.generate(currentProject, finalVersion.trim());
      setFinalMessage(`终版报告已生成：${result.id}`);
      setFinalVersion("");
      await refreshFinalReports();
    } catch (err) {
      setFinalMessage(`终版报告生成失败：${err.message || err}`);
    } finally {
      setFinalLoading(false);
    }
  };

  const signFinal = async () => {
    if (!signingReport) return;
    setFinalLoading(true);
    setFinalMessage("");
    try {
      await atp.finalReports.signOff(signingReport.id, {
        conclusion, note: signNote, signed_by: signedBy,
      });
      setFinalMessage("终版报告已签署。");
      setSigningReport(null);
      await refreshFinalReports();
    } catch (err) {
      setFinalMessage(`签署失败：${err.message || err}`);
    } finally {
      setFinalLoading(false);
    }
  };

  const openArtifact = async (loadFn, type, title) => {
    setArtifactError("");
    try {
      const url = await loadFn();
      if (artifactPreview?.url) URL.revokeObjectURL(artifactPreview.url);
      setArtifactPreview({ url, type, title });
    } catch (err) {
      setArtifactError(err.message || "打开报告失败");
    }
  };

  const closeArtifact = () => {
    if (artifactPreview?.url) URL.revokeObjectURL(artifactPreview.url);
    setArtifactPreview(null);
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="insights" />;
  if (loading) return <LoadingSpinner />;

  const riskItems = selectedReport?.risk_items || [];
  const coverageGaps = selectedReport?.coverage_gaps || [];
  const metrics = selectedReport?.metrics || {};
  const bugStatusDistribution = metrics.bug_status_distribution || {};

  // 指标分组：先展示执行结论，再展示 Bug 与覆盖，避免一堆无语境的小卡片
  const execMetrics = ["total", "passed", "pass_rate", "failed", "skipped", "avg_duration_ms"]
    .filter((k) => metrics[k] !== undefined);
  const bugMetrics = ["bug_count", "open_bug_count", "closed_bug_count", "cluster_count",
                      "root_cause_category", "root_cause_confidence"]
    .filter((k) => metrics[k] !== undefined);
  const coverageMetrics = ["mapping_rate"].filter((k) => metrics[k] !== undefined);
  const otherMetrics = Object.entries(metrics)
    .filter(([k, v]) => typeof v !== "object" && !METRIC_LABELS[k])
    .map(([k]) => k);

  const passRate = Number(metrics.pass_rate ?? 0);
  const toneOf = (key) => {
    if (key === "failed" || key === "failed_count" || key === "open_bug_count") {
      return Number(metrics[key]) > 0 ? "bad" : "ok";
    }
    if (key === "pass_rate") return passRate >= 100 ? "ok" : passRate > 0 ? undefined : "bad";
    if (key === "skipped" || key === "skipped_count") return "muted";
    return undefined;
  };

  return (
    <>
      <PageHeader
        title="报告中心"
        subtitle="执行报告、Bug 闭环与跨运行终版测试报告"
        actions={<button className="btn-primary" onClick={generateFinal} disabled={finalLoading}>
          <span className="mi" style={{ fontSize: 16, verticalAlign: "-3px", marginRight: 4 }}>summarize</span>
          {finalLoading ? "生成中…" : "生成终版报告"}
        </button>}
      />
      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {artifactError && <ErrorMessage message={artifactError} />}

      <div className="card" style={{ marginBottom: 14 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <span className="muted" style={{ fontSize: 12 }}>版本号（可选）</span>
          <input value={finalVersion} onChange={e => setFinalVersion(e.target.value)} placeholder="例如 v2.1.0" style={{ width: 180 }} />
          <button className="btn-sm" onClick={generateFinal} disabled={finalLoading}>汇总当前项目已完成运行</button>
        </div>
        {finalMessage && <div style={{ marginTop: 8, fontSize: 12, color: finalMessage.includes("失败") ? "var(--c-bad-soft)" : "var(--c-ok)" }}>{finalMessage}</div>}
      </div>

      {finalReports.length > 0 && <div style={{ marginBottom: 16 }}>
        <h3 style={{ fontSize: 14, marginBottom: 8 }}>终版测试报告</h3>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 10 }}>
          {finalReports.map(report => <div className="card" key={report.id}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}><strong>{report.version || "未标版本"}</strong><span className="tag">{report.conclusion}</span></div>
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>运行 {report.metrics?.run_count || 0} 轮 · 通过率 {report.metrics?.pass_rate || 0}% · 未关闭 Bug {report.bug_summary?.open_count || 0}</div>
            <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
              {report.html_url && <button className="btn-sm" onClick={() => openArtifact(() => atp.finalReports.fetchHtml(report.id), "html", "终版 HTML 报告")}>HTML</button>}
              {report.pdf_url && <button className="btn-sm" onClick={() => openArtifact(() => atp.finalReports.fetchPdf(report.id), "pdf", "终版 PDF 报告")}>PDF</button>}
              <button className="btn-sm" onClick={() => { setSigningReport(report); setConclusion(report.conclusion === "UNSIGNED" ? "CONDITIONAL" : report.conclusion); setSignNote(report.signoff_note || ""); setSignedBy(report.signed_by || ""); }}>签署</button>
            </div>
          </div>)}
        </div>
      </div>}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 12 }}>
        {reports.map(report => (
          <div className="card" key={report.id}>
            <div style={{ display: "flex", gap: 12, marginBottom: 10 }}>
              <span className="mi" style={{ fontSize: 28, color: "var(--c-primary)" }}>insights</span>
              <div><div style={{ fontSize: 14, fontWeight: 600 }}>{report.name || report.run_name || `执行任务 ${report.run_id?.slice(0, 12) || "unknown"}`}</div><div className="muted mono" style={{ fontSize: 11 }}>{report.created_at ? new Date(report.created_at).toLocaleDateString() : "-"}</div></div>
            </div>
            <p style={{ fontSize: 13, color: "var(--c-text-2)", lineHeight: 1.6, marginBottom: 12 }}>{report.summary?.slice(0, 120) || "暂无摘要"}</p>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn-sm" onClick={() => handleView(report.id)}>查看详情</button>
              {report.html_url && <button onClick={() => openArtifact(() => atp.reports.fetchHtml(report.id), "html", "HTML 报告")} className="btn-sm">HTML</button>}
              {report.pdf_url && <button onClick={() => openArtifact(() => atp.reports.fetchPdf(report.id), "pdf", "PDF 报告")} className="btn-sm">PDF</button>}
            </div>
          </div>))}
      </div>

      {selectedReport && (
        <div className="modal-overlay" style={{ zIndex: 300 }}
                     onClick={() => { setSelectedReport(null); setDetailError(null); }}>
          <div className="modal" style={{ width: "min(1040px, 94vw)", maxHeight: "90vh", overflow: "auto" }}
               onClick={e => e.stopPropagation()}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12,
                          position: "sticky", top: 0, zIndex: 1,
                          background: "var(--c-panel-solid)", paddingBottom: 10,
                          borderBottom: "1px solid var(--c-border-soft)" }}>
              <h3 style={{ fontSize: 16, fontWeight: 700, margin: 0, flex: 1 }}>报告详情</h3>
              <span className="muted" style={{ fontSize: 12 }}>
                {selectedReport.name || selectedReport.run_name || "未命名报告"}
              </span>
              <button className="btn-sm" onClick={() => { setSelectedReport(null); setDetailError(null); }}>关闭</button>
            </div>

            <p style={{ fontSize: 13, color: "var(--c-text-2)", lineHeight: 1.7, marginTop: 0 }}>
              {selectedReport.summary}
            </p>
            {detailError && <ErrorMessage message={detailError} />}

            {execMetrics.length > 0 && (
              <section style={{ marginTop: 14 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-primary)", marginBottom: 8 }}>执行结论</h4>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: 10 }}>
                  {execMetrics.map((key) => (
                    <MetricCard key={key} metricKey={key} value={metrics[key]} tone={toneOf(key)} />
                  ))}
                </div>
              </section>
            )}

            {(bugMetrics.length > 0 || Object.keys(bugStatusDistribution).length > 0) && (
              <section style={{ marginTop: 16 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-primary)", marginBottom: 8 }}>缺陷与根因</h4>
                {bugMetrics.length > 0 && (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: 10 }}>
                    {bugMetrics.map((key) => (
                      <MetricCard key={key} metricKey={key} value={metrics[key]} tone={toneOf(key)} />
                    ))}
                  </div>
                )}
                {Object.keys(bugStatusDistribution).length > 0 && (
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
                    {Object.entries(bugStatusDistribution).map(([status, count]) => (
                      <span key={status} className="tag">{status} {count}</span>
                    ))}
                  </div>
                )}
              </section>
            )}

            {coverageMetrics.length > 0 && (
              <section style={{ marginTop: 16 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-primary)", marginBottom: 8 }}>覆盖</h4>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: 10 }}>
                  {coverageMetrics.map((key) => (
                    <MetricCard key={key} metricKey={key} value={metrics[key]} />
                  ))}
                </div>
              </section>
            )}

            {otherMetrics.length > 0 && (
              <section style={{ marginTop: 16 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-text-3)", marginBottom: 8 }}>其它指标</h4>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {otherMetrics.map((key) => (
                    <span key={key} className="tag">{METRIC_LABELS[key] || key}: {metricText(key, metrics[key])}</span>
                  ))}
                </div>
              </section>
            )}

            {riskItems.length > 0 && (
              <section style={{ marginTop: 16 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-bad-soft)", marginBottom: 6 }}>风险项</h4>
                <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13, color: "var(--c-text-2)", lineHeight: 1.7 }}>
                  {riskItems.map((item, index) => <li key={index}>{item}</li>)}
                </ul>
              </section>
            )}

            {coverageGaps.length > 0 && (
              <section style={{ marginTop: 14 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-primary)", marginBottom: 6 }}>覆盖盲区</h4>
                <ul style={{ margin: 0, paddingLeft: 20, fontSize: 13, color: "var(--c-text-2)", lineHeight: 1.7 }}>
                  {coverageGaps.map((item, index) => <li key={index}>{item}</li>)}
                </ul>
              </section>
            )}

            <section style={{ marginTop: 18 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
                <h4 style={{ fontSize: 13, color: "var(--c-primary)", margin: 0 }}>执行逐步明细</h4>
                {detailLoading && <span className="muted" style={{ fontSize: 11 }}>加载中…</span>}
              </div>
              {!detailLoading && stepResults.length === 0 && (
                <div className="muted" style={{ fontSize: 12 }}>
                  这条报告没有逐步结果（可能是仅人工用例、被跳过，或历史报告未保留步骤）。
                </div>
              )}
              {stepResults.map((result) => <CaseResult key={result.id} result={result} />)}
            </section>

            <div style={{ display: "flex", gap: 8, marginTop: 18 }}>
              {selectedReport.html_url && <button className="btn-sm" onClick={() => openArtifact(() => atp.reports.fetchHtml(selectedReport.id), "html", "HTML 报告")}>打开 HTML 报告</button>}
              {selectedReport.pdf_url && <button className="btn-sm" onClick={() => openArtifact(() => atp.reports.fetchPdf(selectedReport.id), "pdf", "PDF 报告")}>打开 PDF 报告</button>}
            </div>
          </div>
        </div>
      )}

      {signingReport && <div className="modal-overlay" style={{ zIndex: 300 }} onClick={() => setSigningReport(null)}><div className="modal" style={{ width: "min(520px, 92vw)" }} onClick={e => e.stopPropagation()}>
        <h3 style={{ marginTop: 0 }}>签署终版报告 · {signingReport.version || "未标版本"}</h3>
        <select value={conclusion} onChange={e => setConclusion(e.target.value)} style={{ width: "100%", marginBottom: 8 }}><option value="PASSED">通过</option><option value="CONDITIONAL">有条件通过</option><option value="FAILED">不通过</option></select>
        <input value={signedBy} onChange={e => setSignedBy(e.target.value)} placeholder="签署人" style={{ width: "100%", marginBottom: 8 }} />
        <textarea value={signNote} onChange={e => setSignNote(e.target.value)} placeholder="签署结论与备注" rows={4} style={{ width: "100%", resize: "vertical" }} />
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 12 }}><button className="btn-sm" onClick={() => setSigningReport(null)}>取消</button><button className="btn-primary" disabled={finalLoading} onClick={signFinal}>确认签署</button></div>
      </div></div>}

      {artifactPreview && <div className="modal-overlay" style={{ zIndex: 400 }} onClick={closeArtifact}>
        <div className="modal" style={{ width: "min(1180px, 96vw)", height: "min(88vh, 900px)", display: "flex", flexDirection: "column", padding: 14 }} onClick={e => e.stopPropagation()}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}>
            <h3 style={{ margin: 0, flex: 1, fontSize: 16 }}>{artifactPreview.title}</h3>
            <button className="btn-sm" onClick={closeArtifact}>关闭</button>
          </div>
          {artifactPreview.type === "html" ? (
            <iframe title={artifactPreview.title} src={artifactPreview.url} style={{ flex: 1, width: "100%", border: "1px solid var(--c-border-soft)", borderRadius: 8, background: "#fff" }} />
          ) : (
            <object data={artifactPreview.url} type="application/pdf" style={{ flex: 1, width: "100%", border: "1px solid var(--c-border-soft)", borderRadius: 8, background: "#fff" }}>
              <div style={{ padding: 24, color: "var(--c-text-2)" }}>当前浏览器无法内嵌预览 PDF，请关闭弹窗后重试。</div>
            </object>
          )}
        </div>
      </div>}
    </>
  );
}
