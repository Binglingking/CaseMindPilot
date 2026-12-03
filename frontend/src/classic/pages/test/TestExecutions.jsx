import React, { useEffect, useState, useRef } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import { useTestRuns, useTestCases } from "../../../hooks/useData.js";
import * as atp from "../../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import AtpModelBadge from "../../../components/AtpModelBadge.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

export default function TestExecutions() {
  const { currentProject } = useApp();
  const { runs, loading, error, refresh, create, cancel, results } = useTestRuns(currentProject);
  const { cases } = useTestCases(currentProject);
  const [showForm, setShowForm] = useState(false);
  const [selectedCases, setSelectedCases] = useState([]);
  const [runName, setRunName] = useState("");
  const [executionMode, setExecutionMode] = useState("full");
  const [baseUrl, setBaseUrl] = useState("");
  const [showResults, setShowResults] = useState(null);
  const [showReplay, setShowReplay] = useState(null);
  const [openActions, setOpenActions] = useState(null); // 展开动作轨迹的 result id
  const [scenarios, setScenarios] = useState([]);
  const [suiteFilter, setSuiteFilter] = useState(""); // 按场景筛选执行记录
  const pollRef = useRef(null);

  // 动作轨迹时间戳格式化：1230ms → 1.2s
  const fmtT = (t) => (t >= 1000 ? `${(t / 1000).toFixed(1)}s` : `${t || 0}ms`);

  // 场景：执行记录按场景归属，报告与执行页共用这一份映射
  useEffect(() => {
    if (!currentProject) return;
    atp.scenarios.list(currentProject)
      .then((data) => setScenarios(data.items || []))
      .catch(() => setScenarios([]));
  }, [currentProject]);

  const suiteName = (suiteId) => (scenarios.find((s) => s.id === suiteId) || {}).name || "";

  // 自动轮询：当有运行中的 run 时，每 2 秒刷新
  useEffect(() => {
    const hasRunning = runs.some(r => r.status === "RUNNING" || r.status === "QUEUED");
    if (hasRunning && !pollRef.current) {
      pollRef.current = setInterval(() => {
        refresh();
      }, 2000);
    } else if (!hasRunning && pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [runs, refresh]);

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="play_arrow" />;
  if (loading && !runs.length) return <LoadingSpinner />;

  // 场景筛选：'__none__' = 不归属任何场景的临时执行
  const visibleRuns = !suiteFilter
    ? runs
    : suiteFilter === "__none__"
      ? runs.filter((r) => !r.suite_id)
      : runs.filter((r) => r.suite_id === suiteFilter);

  const handleCreateRun = async () => {
    if (selectedCases.length === 0) return;
    // 修复清单#7：模式与被测地址随执行下发——此前永远 full 且不传 base_url，Smoke 必 SKIPPED
    const env = {};
    if (baseUrl.trim()) env.base_url = baseUrl.trim();
    await create({
      project_id: currentProject,
      name: runName || `Run ${new Date().toLocaleString()}`,
      case_ids: selectedCases,
      execution_mode: executionMode,
      env,
    });
    setShowForm(false);
    setSelectedCases([]);
    setRunName("");
  };

  const handleViewResults = async (runId) => {
    const data = await results(runId);
    setShowResults({ runId, data });
  };

  // 修复清单#9：回放入口——README 声称有回放，此前 UI 无任何入口
  const handleViewReplay = async (runId, r) => {
    try {
      const data = await atp.testRuns.replay(runId, r.id);
      setShowReplay({ runId, resultId: r.id, data });
    } catch (e) {
      alert(`回放数据加载失败：${e.message || e}`);
    }
  };

  return (
    <>
      <PageHeader
        title="执行管理"
        subtitle="创建和监控测试执行任务"
        actions={
          <div style={{ display: "flex", gap: "10px", alignItems: "center" }}>
            <AtpModelBadge />
            <select value={suiteFilter} onChange={(e) => setSuiteFilter(e.target.value)}
                    style={{ background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "8px 12px", borderRadius: "10px", fontSize: "13px", outline: "none" }}>
              <option value="">全部执行记录</option>
              <option value="__none__">临时选用例执行</option>
              {scenarios.map((s) => <option key={s.id} value={s.id}>场景：{s.name}</option>)}
            </select>
            <button className="btn-primary" onClick={() => setShowForm(true)}>
              <span className="mi" style={{ fontSize: "16px", verticalAlign: "-3px", marginRight: "4px" }}>play_arrow</span>
              临时选用例执行
            </button>
          </div>
        }
      />
      {error && <ErrorMessage message={error} onRetry={refresh} />}

      {showForm && (
        <div className="card" style={{ marginBottom: "16px" }}>
          <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "12px" }}>创建执行任务</h3>
          <input type="text" value={runName} onChange={e => setRunName(e.target.value)} placeholder="执行名称..." style={{ width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "10px 14px", borderRadius: "10px", fontSize: "13px", marginBottom: "10px", outline: "none" }} />
          <div style={{ display: "flex", gap: "10px", marginBottom: "10px" }}>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginBottom: "6px" }}>执行模式：</div>
              <select value={executionMode} onChange={e => setExecutionMode(e.target.value)} style={{ width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "8px 12px", borderRadius: "10px", fontSize: "13px", outline: "none" }}>
                <option value="full">Full — 真实浏览器执行（Playwright）</option>
                <option value="smoke">Smoke — API 快速验证（不启动浏览器）</option>
                <option value="auto">Auto — 智能选择</option>
              </select>
            </div>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginBottom: "6px" }}>被测系统地址 (base_url)：</div>
              <input type="text" value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="https://被测系统地址（Smoke 必填，Full 可选）" style={{ width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "8px 12px", borderRadius: "10px", fontSize: "13px", outline: "none" }} />
            </div>
          </div>
          {executionMode === "smoke" && (
            <div style={{ fontSize: "12px", color: "var(--c-warn, #d97706)", marginBottom: "10px" }}>
              Smoke 模式执行结构化 API 请求：用例需已有请求步骤（接口文档生成后确认，或手工填写），且上方 base_url 必填。
            </div>
          )}
          <div style={{ marginBottom: "10px" }}>
            <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginBottom: "6px" }}>选择用例 (已选 {selectedCases.length} 个):</div>
            <div style={{ maxHeight: "200px", overflow: "auto" }}>
              {cases.map(tc => (
                <label key={tc.id} style={{ display: "flex", alignItems: "center", gap: "8px", padding: "4px 0", fontSize: "13px", cursor: "pointer" }}>
                  <input type="checkbox" checked={selectedCases.includes(tc.id)} onChange={() => setSelectedCases(prev => prev.includes(tc.id) ? prev.filter(id => id !== tc.id) : [...prev, tc.id])} />
                  {tc.title}
                </label>
              ))}
            </div>
          </div>
          <div style={{ display: "flex", gap: "10px" }}>
            <button className="btn-primary" onClick={handleCreateRun}>开始执行</button>
            <button className="btn-sm" onClick={() => setShowForm(false)}>取消</button>
          </div>
        </div>
      )}

      {visibleRuns.length === 0 ? (
        <EmptyState message={suiteFilter ? "该筛选条件下暂无执行记录" : "暂无执行记录"}
                    action="临时选用例执行" onAction={() => setShowForm(true)} icon="play_arrow" />
      ) : (
        visibleRuns.map(run => {
          const progress = run.progress || {};
          const percent = progress.percent || 0;
          const isRunning = run.status === "RUNNING" || run.status === "QUEUED";
          return (
            <div className="card" key={run.id}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <h3 style={{ fontSize: "14px", fontWeight: 600, margin: 0 }}>
                    {run.name}
                    {(run.execution_mode && run.execution_mode !== "full") && (
                      <span style={{ marginLeft: "8px", fontSize: "10px", padding: "1px 8px", borderRadius: "4px", background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)", verticalAlign: "1px" }}>
                        {String(run.execution_mode).toUpperCase()}
                      </span>
                    )}
                  </h3>
                  <span style={{ fontSize: "11px", color: "var(--c-text-4)", fontFamily: "'Space Grotesk', monospace" }}>{new Date(run.created_at).toLocaleString()}</span>
                  {run.suite_id && (
                    <span style={{ marginLeft: "10px", fontSize: "11px", padding: "1px 8px", borderRadius: "8px",
                                   background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>
                      场景 · {suiteName(run.suite_id) || run.suite_id.slice(0, 8)}
                    </span>
                  )}
                  {!run.suite_id && (
                    <span style={{ marginLeft: "10px", fontSize: "11px", color: "var(--c-text-4)" }}>临时选用例执行</span>
                  )}
                  {run.env?.base_url && <span style={{ fontSize: "11px", color: "var(--c-text-4)", marginLeft: "10px", fontFamily: "'Space Grotesk', monospace" }}>{run.env.base_url}</span>}
                </div>
                <StatusBadge status={run.status} />
              </div>
              <div style={{ marginTop: "10px", height: "6px", borderRadius: "3px", background: "var(--c-border-soft)", overflow: "hidden" }}>
                <div style={{ width: `${percent}%`, height: "100%", borderRadius: "3px", background: "linear-gradient(135deg, var(--c-primary), var(--c-primary-deep))", transition: "width 0.5s ease" }} />
              </div>
              <div style={{ display: "flex", justifyContent: "space-between", marginTop: "6px", fontSize: "12px", color: "var(--c-text-3)" }}>
                <span>{progress.message || "Pending"}</span>
                <span style={{ fontFamily: "'Space Grotesk', monospace" }}>{progress.current || 0}/{progress.total || 0} ({percent}%)</span>
              </div>
              {isRunning && (progress.actions?.length > 0) && (
                <div style={{
                  marginTop: "10px", padding: "8px 10px", borderRadius: "8px",
                  background: "rgba(var(--c-deep-rgb),0.5)", border: "1px solid var(--c-border-soft)",
                }}>
                  <div style={{ fontSize: "11px", color: "var(--c-text-4)", marginBottom: "4px", display: "flex", alignItems: "center", gap: "6px" }}>
                    <span style={{ width: "6px", height: "6px", borderRadius: "50%", background: "var(--c-ok, #16a34a)", display: "inline-block", animation: "pulse 1.2s infinite" }} />
                    AI 正在执行的操作（实时）
                  </div>
                  {progress.actions.slice(-8).map((a, i) => (
                    <div key={`${a.t}-${i}`} style={{
                      fontFamily: "'Space Grotesk', monospace", fontSize: "11px",
                      color: "var(--c-text-2)", padding: "1px 0", wordBreak: "break-all",
                    }}>
                      <span style={{ color: "var(--c-text-4)", marginRight: "6px" }}>{fmtT(a.t)}</span>
                      <span style={{ color: "var(--c-primary)", marginRight: "6px" }}>{a.action}</span>
                      <span style={{ color: "var(--c-text-3)" }}>{a.detail}</span>
                    </div>
                  ))}
                </div>
              )}
              {run.summary && (run.summary.passed !== undefined) && (
                <div style={{ display: "flex", gap: "16px", marginTop: "8px", fontSize: "12px" }}>
                  <span style={{ color: "#16a34a" }}>✓ {run.summary.passed} 通过</span>
                  <span style={{ color: "#dc2626" }}>✗ {run.summary.failed || 0} 失败</span>
                  <span style={{ color: "var(--c-primary)", fontFamily: "'Space Grotesk', monospace" }}>{run.summary.pass_rate}%</span>
                </div>
              )}
              <div style={{ display: "flex", gap: "8px", marginTop: "10px" }}>
                {isRunning && <button className="btn-sm" style={{ color: "var(--c-bad-soft)", borderColor: "rgba(var(--c-bad-soft-rgb),0.3)" }} onClick={() => cancel(run.id)}>取消执行</button>}
                {(run.status === "PASSED" || run.status === "FAILED" || run.status === "BLOCKED") && (
                  <button className="btn-sm" onClick={() => handleViewResults(run.id)}>查看结果</button>
                )}
              </div>
              {showResults && showResults.runId === run.id && (
                <div style={{ marginTop: "12px", borderTop: "1px solid var(--c-border-soft)", paddingTop: "12px" }}>
                  {(showResults.data || []).map((r, i) => {
                    const diagnosis = r.ai_diagnosis || {};
                    return (
                      <div key={i} style={{ padding: "6px 0", borderBottom: "1px solid rgba(var(--c-card2-rgb),0.5)", fontSize: "12px" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: "10px", marginBottom: "4px" }}>
                          <StatusBadge status={r.status} />
                          <span style={{ fontFamily: "'Space Grotesk', monospace", color: "var(--c-text-3)" }}>{r.case_id?.slice(-8)}</span>
                          <span style={{ color: "var(--c-text-4)" }}>{r.duration_ms}ms</span>
                          {diagnosis.category && (
                            <span style={{ fontSize: "10px", padding: "1px 6px", borderRadius: "4px", background: diagnosis.category === "BUG" ? "rgba(220,38,38,0.15)" : "rgba(var(--c-primary-rgb),0.1)", color: diagnosis.category === "BUG" ? "var(--c-bad-soft)" : "var(--c-primary)" }}>
                              {diagnosis.category}
                            </span>
                          )}
                          {r.has_replay && (
                            <button className="btn-sm" style={{ fontSize: "11px", padding: "2px 8px", color: "var(--c-primary)", borderColor: "rgba(var(--c-primary-rgb),0.3)" }}
                              onClick={() => handleViewReplay(run.id, r)}>
                              回放
                            </button>
                          )}
                        </div>
                        {diagnosis.root_cause && (
                          <div style={{ color: "var(--c-text-4)", marginLeft: "60px", fontSize: "11px" }}>
                            {diagnosis.root_cause}
                          </div>
                        )}
                        {(r.step_results?.length > 0) && (
                          <details style={{ marginLeft: "60px", marginTop: "5px" }}>
                            <summary style={{ cursor: "pointer", color: "var(--c-primary)" }}>
                              步骤结果 ({r.step_results.length})
                            </summary>
                            <div style={{ maxHeight: "220px", overflowY: "auto", marginTop: "6px" }}>
                              {r.step_results.map((step, index) => (
                                <div key={index} style={{ padding: "4px 0", borderBottom: "1px solid var(--c-border-soft)" }}>
                                  <StatusBadge status={step.status} /> {step.step_no || index + 1}. {step.action}
                                  <span className="muted"> · {step.duration_ms || 0}ms</span>
                                  {step.actual && <span className="muted"> · {step.actual}</span>}
                                  {step.error && <div style={{ color: "var(--c-bad-soft)", wordBreak: "break-word" }}>{step.error}</div>}
                                </div>
                              ))}
                            </div>
                          </details>
                        )}
                        {(r.actions?.length > 0) && (
                          <div style={{ marginLeft: "60px", marginTop: "4px" }}>
                            <button
                              className="btn-sm"
                              style={{ fontSize: "11px", padding: "2px 8px", color: "var(--c-primary)", borderColor: "rgba(var(--c-primary-rgb),0.3)" }}
                              onClick={() => setOpenActions(openActions === r.id ? null : r.id)}
                            >
                              执行动作 ({r.actions.length}) {openActions === r.id ? "▲" : "▼"}
                            </button>
                            {openActions === r.id && (
                              <div style={{
                                marginTop: "6px", padding: "8px 10px", borderRadius: "8px",
                                background: "rgba(var(--c-deep-rgb),0.5)",
                                maxHeight: "220px", overflowY: "auto",
                              }}>
                                {r.actions.map((a, ai) => (
                                  <div key={ai} style={{
                                    fontFamily: "'Space Grotesk', monospace", fontSize: "11px",
                                    color: "var(--c-text-2)", padding: "1px 0", wordBreak: "break-all",
                                  }}>
                                    <span style={{ color: "var(--c-text-4)", marginRight: "6px" }}>{fmtT(a.t)}</span>
                                    <span style={{ color: "var(--c-primary)", marginRight: "6px" }}>{a.action}</span>
                                    <span style={{ color: "var(--c-text-3)" }}>{a.detail}</span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                        {showReplay && showReplay.resultId === r.id && (
                          <div style={{ marginLeft: "60px", marginTop: "6px", padding: "8px 10px", borderRadius: "8px", background: "rgba(var(--c-deep-rgb),0.5)", fontSize: "11px" }}>
                            {showReplay.data?.available ? (
                              <>
                                <div style={{ color: "var(--c-text-2)", marginBottom: "4px" }}>
                                  回放数据：DOM 快照 {showReplay.data.dom_snapshots?.length || 0} 条
                                </div>
                                {showReplay.data.video_url && (
                                  <div style={{ fontFamily: "'Space Grotesk', monospace", color: "var(--c-primary)", wordBreak: "break-all" }}>
                                    🎬 视频：{showReplay.data.video_url}
                                  </div>
                                )}
                                {showReplay.data.trace_url && (
                                  <div style={{ fontFamily: "'Space Grotesk', monospace", color: "var(--c-primary)", wordBreak: "break-all" }}>
                                    🔍 Trace：{showReplay.data.trace_url}
                                  </div>
                                )}
                              </>
                            ) : (
                              <span style={{ color: "var(--c-text-4)" }}>该结果没有可用的回放数据（视频/DOM 快照）</span>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })
      )}
    </>
  );
}
