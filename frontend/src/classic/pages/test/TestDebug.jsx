import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useApp } from "../../../context/AppContext.jsx";
import * as atp from "../../../api/atp.js";
import { artifactUrl } from "../../../config.js";
import PageHeader from "../../components/PageHeader.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

// 调试运行 = 单用例 run + 可见浏览器。复用既有 POST /runs 与 SSE 进度通道，
// 不新建执行引擎；这条 run 同样出现在「执行管理」里，不会成为影子数据。
const AUTO_LABELS = {
  MANUAL_ONLY: "仅人工",
  PENDING_CONFIRM: "待确认",
  READY: "可执行",
  VERIFIED: "已验证",
  FAILED: "失败",
  DRAFT: "草稿",
};

const TERMINAL = ["PASSED", "FAILED", "BLOCKED", "CANCELED"];

export default function TestDebug() {
  const { currentProject } = useApp();
  const location = useLocation();
  const [cases, setCases] = useState([]);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [keyword, setKeyword] = useState("");
  const [selectedCase, setSelectedCase] = useState("");
  const [activeRun, setActiveRun] = useState(null);
  const [progress, setProgress] = useState(null);
  const [results, setResults] = useState([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [openActions, setOpenActions] = useState(null);
  const pollRef = useRef(null);

  const load = useCallback(async () => {
    if (!currentProject) return;
    setLoading(true);
    setError("");
    try {
      const [caseRes, runRes] = await Promise.all([
        // 用例调试只针对 WebUI 用例（API 用例在「API 用例」页内直接运行）
        atp.testCases.list(currentProject, { kind: "web", page_size: 500 }),
        atp.testRuns.list(currentProject),
      ]);
      setCases(caseRes.items || []);
      // 最近调试记录：名称以「调试」开头的 run（调试运行统一命名，便于汇总）
      const debugRuns = (runRes || []).filter((r) => (r.name || "").startsWith("调试"));
      setRuns(debugRuns.slice(0, 20));
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  }, [currentProject]);

  useEffect(() => { load(); }, [load]);

  // 深链：从用例详情「调试运行」跳来时带 ?case_id=
  useEffect(() => {
    const cid = new URLSearchParams(location.search).get("case_id");
    if (cid) setSelectedCase(cid);
  }, [location.search]);

  const refreshRun = useCallback(async (runId) => {
    try {
      const [run, res] = await Promise.all([
        atp.testRuns.get(runId),
        atp.testRuns.results(runId),
      ]);
      setActiveRun(run);
      setProgress(run.progress || null);
      setResults(res || []);
      if (TERMINAL.includes(run.status)) {
        if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
        load();
      }
    } catch (e) {
      setNotice(`调试记录加载失败：${e.message || e}`);
    }
  }, [load]);

  useEffect(() => () => { if (pollRef.current) clearInterval(pollRef.current); }, []);

  const startDebug = async (caseId) => {
    const target = caseId || selectedCase;
    if (!target) { setNotice("请先选择要调试的用例"); return; }
    setBusy(true);
    setNotice("");
    setResults([]);
    setProgress({ message: "已提交调试运行，正在启动可见浏览器…" });
    try {
      const run = await atp.testCases.debugRun(
        currentProject, target, `调试 ${new Date().toLocaleString()}`,
      );
      setActiveRun(run);
      setOpenActions(null);
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(() => refreshRun(run.id), 1500);
      await refreshRun(run.id);
    } catch (e) {
      setNotice(`调试运行启动失败：${e.message || e}`);
      setProgress(null);
    } finally {
      setBusy(false);
    }
  };

  const fmtT = (t) => (t >= 1000 ? `${(t / 1000).toFixed(1)}s` : `${t || 0}ms`);

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="bug_report" />;
  if (loading && !cases.length) return <LoadingSpinner />;

  const filtered = keyword
    ? cases.filter((c) => (c.title || "").toLowerCase().includes(keyword.toLowerCase()))
    : cases;
  const picked = cases.find((c) => c.id === selectedCase) || null;

  return (
    <>
      <PageHeader
        title="用例调试"
        subtitle="单用例调试运行：弹出可见浏览器、实时回传每一步结果，跑完可直接看截图与控制台。"
        actions={<button className="btn-sm" onClick={load}>刷新</button>}
      />
      {error && <ErrorMessage message={error} onRetry={load} />}
      {notice && (
        <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                      background: "rgba(var(--c-warn-rgb),0.12)", color: "var(--c-warn)" }}>{notice}</div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "minmax(280px, 380px) 1fr", gap: "16px", alignItems: "start" }}>
        <div className="card">
          <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "10px" }}>选择用例</h3>
          <input placeholder="搜索用例标题…" value={keyword} onChange={(e) => setKeyword(e.target.value)}
                 style={{ width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)",
                          color: "var(--c-text)", padding: "9px 12px", borderRadius: "10px", fontSize: "13px",
                          outline: "none", marginBottom: "10px" }} />
          <div style={{ maxHeight: "320px", overflowY: "auto", border: "1px solid var(--c-border-soft)", borderRadius: "10px" }}>
            {filtered.length === 0 && <div style={{ padding: "12px", fontSize: "13px", color: "var(--c-text-4)" }}>没有匹配的用例</div>}
            {filtered.map((c) => (
              <div key={c.id} onClick={() => setSelectedCase(c.id)}
                   style={{ padding: "8px 12px", cursor: "pointer", borderBottom: "1px solid var(--c-border-soft)",
                            background: selectedCase === c.id ? "rgba(var(--c-primary-rgb),0.1)" : "transparent" }}>
                <div style={{ fontSize: "13px", marginBottom: "3px" }}>{c.title}</div>
                <StatusBadge status={c.automation_status} labels={AUTO_LABELS} />
              </div>
            ))}
          </div>
          <button className="btn-primary" style={{ width: "100%", marginTop: "12px" }}
                  disabled={busy || !selectedCase} onClick={() => startDebug()}>
            <span className="mi" style={{ fontSize: "16px", verticalAlign: "-3px", marginRight: "4px" }}>play_arrow</span>
            调试运行（可见浏览器）
          </button>
          {picked && picked.automation_status === "MANUAL_ONLY" && (
            <div style={{ marginTop: "10px", fontSize: "12px", color: "var(--c-warn)", lineHeight: 1.6 }}>
              这条用例没有执行步骤（仅人工），调试会返回「未执行」。请先在用例里录制或编辑执行步骤。
            </div>
          )}
          {picked && picked.automation_status === "PENDING_CONFIRM" && (
            <div style={{ marginTop: "10px", fontSize: "12px", color: "var(--c-warn)", lineHeight: 1.6 }}>
              这是一份 AI 草稿，需在用例详情里「确认草稿」后才能执行。
            </div>
          )}
        </div>

        <div>
          <div className="card" style={{ marginBottom: "16px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "10px", marginBottom: "10px" }}>
              <h3 style={{ fontSize: "14px", fontWeight: 600, margin: 0 }}>本次调试</h3>
              {activeRun && <StatusBadge status={activeRun.status} />}
              {activeRun && <span style={{ fontSize: "12px", color: "var(--c-text-4)", fontFamily: "monospace" }}>{activeRun.id.slice(0, 8)}</span>}
            </div>
            {!activeRun && !progress && (
              <div style={{ fontSize: "13px", color: "var(--c-text-4)", padding: "16px 0" }}>
                左侧选择用例后点「调试运行」，这里会显示实时步骤结果。
              </div>
            )}
            {progress && (
              <div style={{ fontSize: "13px", color: "var(--c-text-2)", marginBottom: "10px" }}>
                {progress.message || "执行中…"}
                {typeof progress.percent === "number" && (
                  <span style={{ marginLeft: "8px", color: "var(--c-text-4)" }}>{Math.round(progress.percent)}%</span>
                )}
              </div>
            )}
            {results.map((r) => (
              <div key={r.id} style={{ borderTop: "1px solid var(--c-border-soft)", paddingTop: "10px" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "6px" }}>
                  <StatusBadge status={r.status} />
                  <span style={{ fontSize: "12px", color: "var(--c-text-4)" }}>{r.duration_ms || 0}ms</span>
                  {r.screenshots?.length > 0 && (
                    <a href={artifactUrl(r.screenshots[0])} target="_blank" rel="noreferrer"
                       style={{ fontSize: "12px", color: "var(--c-primary)" }}>截图</a>
                  )}
                </div>
                {(r.step_results || []).map((step, index) => (
                  <div key={index} style={{ fontSize: "13px", padding: "3px 0", color: "var(--c-text-2)" }}>
                    <StatusBadge status={step.status} />
                    <span style={{ marginLeft: "6px" }}>{step.step_no || index + 1}. {step.action}</span>
                    <span style={{ color: "var(--c-text-4)" }}> · {step.duration_ms || 0}ms</span>
                    {step.actual && <span style={{ color: "var(--c-text-3)" }}> · {step.actual}</span>}
                    {step.detail && <div style={{ color: "var(--c-text-4)", fontSize: "12px" }}>{step.detail}</div>}
                    {step.error && <div style={{ color: "var(--c-bad-soft)", fontSize: "12px", wordBreak: "break-word" }}>{step.error}</div>}
                  </div>
                ))}
                {r.actions?.length > 0 && (
                  <div style={{ marginTop: "6px" }}>
                    <button className="btn-sm" style={{ fontSize: "11px", padding: "2px 8px" }}
                            onClick={() => setOpenActions(openActions === r.id ? null : r.id)}>
                      执行动作 ({r.actions.length}) {openActions === r.id ? "▲" : "▼"}
                    </button>
                    {openActions === r.id && (
                      <div style={{ marginTop: "6px", padding: "8px 10px", borderRadius: "8px",
                                    background: "rgba(var(--c-deep-rgb),0.5)", maxHeight: "200px", overflowY: "auto" }}>
                        {r.actions.map((a, ai) => (
                          <div key={ai} style={{ fontFamily: "monospace", fontSize: "11px", color: "var(--c-text-2)",
                                                 padding: "1px 0", wordBreak: "break-all" }}>
                            <span style={{ color: "var(--c-text-4)", marginRight: "6px" }}>{fmtT(a.t)}</span>
                            <span style={{ color: "var(--c-primary)", marginRight: "6px" }}>{a.action}</span>
                            <span style={{ color: "var(--c-text-3)" }}>{a.detail}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                {r.console_logs && (
                  <details style={{ marginTop: "6px" }}>
                    <summary style={{ cursor: "pointer", fontSize: "12px", color: "var(--c-primary)" }}>控制台日志</summary>
                    <pre style={{ fontSize: "11px", color: "var(--c-text-3)", whiteSpace: "pre-wrap", maxHeight: "180px", overflowY: "auto" }}>{r.console_logs}</pre>
                  </details>
                )}
              </div>
            ))}
          </div>

          <div className="card">
            <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "10px" }}>最近调试记录</h3>
            {runs.length === 0 && <div style={{ fontSize: "13px", color: "var(--c-text-4)" }}>还没有调试记录</div>}
            {runs.map((run) => (
              <div key={run.id} style={{ display: "flex", alignItems: "center", gap: "10px", padding: "6px 0",
                                         borderBottom: "1px solid var(--c-border-soft)" }}>
                <StatusBadge status={run.status} />
                <span style={{ fontSize: "13px", flex: 1 }}>{run.name}</span>
                <span style={{ fontSize: "11px", color: "var(--c-text-4)", fontFamily: "monospace" }}>{run.created_at}</span>
                <button className="btn-sm" disabled={busy} onClick={() => startDebug(run.case_ids?.[0])}>重跑</button>
                <button className="btn-sm" onClick={() => refreshRun(run.id)}>查看</button>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
