import React, { useEffect, useRef, useState } from "react";
import { useLocation } from 'react-router-dom';
import { useApp } from "../../context/AppContext.jsx";
import { useReports } from "../../hooks/useData.js";
import * as atp from "../../api/atp.js";
import { artifactUrl } from "../../config.js";
import PageHeader from "../../components/PageHeader.jsx";
import { Download, FileText } from 'lucide-react';
import DialogLayer from '../../components/DialogLayer.jsx';
import { Panel, PanelHeading } from '../../components/Workspace.jsx';
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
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
    <div className="report-metric" style={{ padding: "10px 12px", background: "rgba(var(--c-deep-rgb),0.4)",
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
<div className="report-step" data-evidence={!!shot}>
      <div className="report-step-copy">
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
        <div className="report-step-error"><strong>步骤失败</strong><p>{step.error}</p></div>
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

      </div>
      {shot && (
        <div className="report-step-evidence">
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
  const { state: intent } = useLocation();
  const { reports, loading, error, refresh, get } = useReports(currentProject);
  const [selectedReport, setSelectedReport] = useState(null);
  const [detailError, setDetailError] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const requestSequence = useRef(0);
  const [finalReports, setFinalReports] = useState([]);
  const [finalVersion, setFinalVersion] = useState("");
  const [finalForm, setFinalForm] = useState(intent?.create === 'final-report');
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
    const request = ++requestSequence.current;
    setDetailError(null);
    setStepResults([]);
    setDetailLoading(true);
    setSelectedReport(reports.find(report => report.id === reportId) || null);
    try {
      const report = await get(reportId);
      if (request !== requestSequence.current) return;
      setSelectedReport(report);
      if (report?.run_id) {
        const results = await atp.testRuns.results(report.run_id).catch(() => []);
        if (request === requestSequence.current) setStepResults(results || []);
      }
    } catch (error) {
      if (request === requestSequence.current) setDetailError(error.message || '加载报告详情失败');
    } finally {
      if (request === requestSequence.current) setDetailLoading(false);
    }
  };
  const firstReport = reports[0]?.id;
  const targetReport = reports.find(report => report.id === intent?.reportId)?.id || firstReport;
  useEffect(() => {
    if (targetReport) handleView(targetReport);
    return () => { requestSequence.current += 1; };
  }, [targetReport]);

  const generateFinal = async () => {
    setFinalLoading(true);
    setFinalMessage("");
    try {
      const result = await atp.finalReports.generate(currentProject, finalVersion.trim());
      setFinalMessage(`终版报告已生成：${result.id}`);
      setFinalVersion("");
      setFinalForm(false);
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

  if (!currentProject) return <><PageHeader title="报告中心" /><Panel><EmptyState message="请先选择一个项目" icon="insights" /></Panel></>;
  if (loading) return <LoadingSpinner />;

  const riskItems = selectedReport?.risk_items || [];
  const coverageGaps = selectedReport?.coverage_gaps || [];
  const metrics = selectedReport?.metrics || {};
  const bugStatusDistribution = metrics.bug_status_distribution || {};

  // 指标分组：先展示执行结论，再展示 Bug 与覆盖，避免一堆无语境的小卡片
  const execMetrics = ["total", "passed", "failed", "pass_rate", "skipped", "avg_duration_ms"]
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
        actions={<button className="btn-primary" onClick={() => { setFinalMessage(''); setFinalForm(true); }} disabled={finalLoading}>
          <FileText size={16} aria-hidden="true" />
          {finalLoading ? "生成中…" : "生成终版报告"}
        </button>}
      />
      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {artifactError && <ErrorMessage message={artifactError} />}

      {finalMessage && !finalForm && <div className={`ui-notice${finalMessage.includes('失败') ? ' ui-notice-error' : ''}`} role="status">{finalMessage}</div>}
      {finalForm && <DialogLayer label="生成终版报告" onDismiss={finalLoading ? undefined : () => setFinalForm(false)}>
        <div className="modal modal-plain" style={{ width: 'min(480px, 100%)' }}>
          <PanelHeading title="生成终版报告" description="汇总当前项目已完成的执行。" />
          <label>版本号（可选）<input data-dialog-focus className="ui-block-field" value={finalVersion} onChange={event => setFinalVersion(event.target.value)} placeholder="例如 v2.1.0" /></label>
          {finalMessage && <p className="ui-notice ui-notice-error" role="alert">{finalMessage}</p>}
          <div className="ui-actions case-edit-actions"><button className="ui-button" disabled={finalLoading} onClick={() => setFinalForm(false)}>取消</button><button className="btn-primary" disabled={finalLoading} onClick={generateFinal}>{finalLoading ? '生成中…' : '生成报告'}</button></div>
        </div>
      </DialogLayer>}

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

      <div className="ui-grid report-workspace">
        <Panel className="ui-selection-panel">
          <PanelHeading title="执行报告" />
          <div className="ui-selection-list">{reports.map(report => {
            const isSelected = report.id === selectedReport?.id;
            const failed = report.metrics?.failed;
            return <button type="button" className="ui-selection-item report-choice" key={report.id} aria-pressed={isSelected} onClick={() => handleView(report.id)}>
              <span><strong>{report.name || report.run_name || `执行报告 ${report.run_id?.slice(0, 8) || ''}`}</strong><small>{report.created_at ? new Date(report.created_at).toLocaleString() : '—'}</small></span>
              {failed != null && <StatusBadge status={Number(failed) ? 'FAILED' : 'PASSED'} />}
            </button>;
          })}</div>
          {!reports.length && <EmptyState message="暂无执行报告" icon="insights" />}
        </Panel>
        {!selectedReport ? <Panel><EmptyState message="选择一份报告查看详情" icon="insights" /></Panel> : (
          <Panel className="report-detail">
            <PanelHeading title={selectedReport.name || selectedReport.run_name || '报告详情'} description={`${selectedReport.created_at ? new Date(selectedReport.created_at).toLocaleString() : ''} · ${currentProject}`} actions={<div className="ui-actions">
              {selectedReport.html_url && <button className="ui-button" onClick={() => openArtifact(() => atp.reports.fetchHtml(selectedReport.id), 'html', 'HTML 报告')}><Download size={15} aria-hidden="true" />HTML</button>}
              {selectedReport.pdf_url && <button className="ui-button" onClick={() => openArtifact(() => atp.reports.fetchPdf(selectedReport.id), 'pdf', 'PDF 报告')}><Download size={15} aria-hidden="true" />PDF</button>}
            </div>} />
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
<h4 className="ui-section-title">执行逐步明细与证据</h4>
                {detailLoading && <span className="muted" style={{ fontSize: 11 }}>加载中…</span>}
              </div>
              {!detailLoading && stepResults.length === 0 && (
                <div className="muted" style={{ fontSize: 12 }}>
                  这条报告没有逐步结果（可能是仅人工用例、被跳过，或历史报告未保留步骤）。
                </div>
              )}
              {stepResults.map((result) => <CaseResult key={result.id} result={result} />)}
            </section>

          </Panel>
        )}
      </div>

      {signingReport && <DialogLayer label="签署终版报告" onDismiss={() => setSigningReport(null)}><div className="modal modal-plain" style={{ width: "min(520px, 92vw)" }} onClick={e => e.stopPropagation()}>
        <h3 style={{ marginTop: 0 }}>签署终版报告 · {signingReport.version || "未标版本"}</h3>
        <select value={conclusion} onChange={e => setConclusion(e.target.value)} style={{ width: "100%", marginBottom: 8 }}><option value="PASSED">通过</option><option value="CONDITIONAL">有条件通过</option><option value="FAILED">不通过</option></select>
        <input value={signedBy} onChange={e => setSignedBy(e.target.value)} placeholder="签署人" style={{ width: "100%", marginBottom: 8 }} />
        <textarea value={signNote} onChange={e => setSignNote(e.target.value)} placeholder="签署结论与备注" rows={4} style={{ width: "100%", resize: "vertical" }} />
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 12 }}><button className="btn-sm" onClick={() => setSigningReport(null)}>取消</button><button className="btn-primary" disabled={finalLoading} onClick={signFinal}>确认签署</button></div>
      </div></DialogLayer>}

      {artifactPreview && <DialogLayer label="报告附件预览" onDismiss={closeArtifact}>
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
      </DialogLayer>}
    </>
  );
}
