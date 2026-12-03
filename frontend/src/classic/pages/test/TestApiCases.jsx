import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import * as atp from "../../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import ApiSpecsPanel from "./TestApiSpecs.jsx";
import { AUTO_LABELS } from "./TestWebCases.jsx";

const inputStyle = {
  width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)",
  color: "var(--c-text)", padding: "10px 14px", borderRadius: "10px", fontSize: "13px", outline: "none",
};

function TabButton({ active, onClick, children }) {
  return (
    <button onClick={onClick}
            style={{
              border: 0, background: "transparent", cursor: "pointer", padding: "8px 14px",
              fontSize: "13px", fontWeight: active ? 700 : 500,
              color: active ? "var(--c-primary)" : "var(--c-text-3)",
              borderBottom: active ? "2px solid var(--c-primary)" : "2px solid transparent",
            }}>{children}</button>
  );
}

/** 请求步骤的简表：method/path/断言/实际（就地展示执行结果用）。 */
function StepTable({ steps }) {
  if (!steps?.length) return <div style={{ fontSize: "12px", color: "var(--c-text-4)" }}>没有步骤明细。</div>;
  return (
    <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px", marginTop: "6px" }}>
      <thead>
        <tr style={{ color: "var(--c-text-3)", textAlign: "left" }}>
          <th style={{ padding: "4px 6px" }}>#</th>
          <th style={{ padding: "4px 6px" }}>请求</th>
          <th style={{ padding: "4px 6px" }}>状态</th>
          <th style={{ padding: "4px 6px" }}>耗时</th>
          <th style={{ padding: "4px 6px" }}>断言 / 实际</th>
        </tr>
      </thead>
      <tbody>
        {steps.map((s, i) => (
          <tr key={i} style={{ borderTop: "1px solid var(--c-border-soft)" }}>
            <td style={{ padding: "4px 6px" }}>{s.step_no || i + 1}</td>
            <td style={{ padding: "4px 6px", fontFamily: "monospace", wordBreak: "break-all" }}>
              {s.request_summary
                ? `${s.request_summary.method} ${s.request_summary.path}`
                : (s.action || "—")}
            </td>
            <td style={{ padding: "4px 6px" }}><StatusBadge status={s.status} /></td>
            <td style={{ padding: "4px 6px", color: "var(--c-text-4)" }}>{s.duration_ms || 0}ms</td>
            <td style={{ padding: "4px 6px", color: "var(--c-text-3)", wordBreak: "break-word" }}>
              {s.assert_detail || s.detail || s.error || "—"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * API 用例页：Tab 1 是用例列表（页内直接运行，不启动浏览器）；
 * Tab 2 是接口文档（导入契约、按端点生成待确认用例）。
 */
export default function TestApiCases() {
  const { currentProject } = useApp();
  const [tab, setTab] = useState("cases");

  const [cases, setCases] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [expanded, setExpanded] = useState("");
  const [runResults, setRunResults] = useState({});
  const [newForm, setNewForm] = useState(null);
  const [editor, setEditor] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(null);
  const [importJson, setImportJson] = useState(null);

  const load = useCallback(async () => {
    if (!currentProject) return;
    setLoading(true);
    setError("");
    try {
      const data = await atp.testCases.list(currentProject, {
        kind: "api", keyword, status: statusFilter, page_size: 200,
      });
      setCases(data.items || []);
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  }, [currentProject, keyword, statusFilter]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { setExpanded(""); setRunResults({}); }, [currentProject]);

  const stats = useMemo(() => {
    const count = (s) => cases.filter((c) => c.automation_status === s).length;
    return { total: cases.length, ready: count("READY") + count("VERIFIED"), pending: count("PENDING_CONFIRM") };
  }, [cases]);

  const createCase = async () => {
    if (!newForm?.title.trim()) { setNotice("请填写用例名称"); return; }
    setBusy(true); setNotice("");
    try {
      await atp.testCases.create({ project_id: currentProject, kind: "api", title: newForm.title.trim() });
      setNewForm(null);
      setNotice("已创建 API 用例；点「编辑请求步骤」填写结构化请求。");
      await load();
    } catch (e) { setNotice(`创建失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  // API 用例页内直接跑（smoke 方式，不启动浏览器），结果就地展开
  const runCase = async (tc) => {
    setBusy(true); setNotice("");
    try {
      const run = await atp.testRuns.create({
        project_id: currentProject, case_ids: [tc.id],
        name: `API 运行 ${tc.title}`, execution_mode: "smoke",
      });
      let latest = null;
      for (let i = 0; i < 30; i += 1) {
        await new Promise((r) => setTimeout(r, 1000));
        const current = await atp.testRuns.get(run.id);
        if (["PASSED", "FAILED", "BLOCKED", "CANCELED"].includes(current.status)) {
          latest = current;
          break;
        }
        latest = current;
      }
      const results = await atp.testRuns.results(run.id);
      setRunResults((prev) => ({ ...prev, [tc.id]: { run: latest, results: results || [] } }));
      setExpanded(tc.id);
      setNotice(`运行结束：${latest?.status || "未知"}。`);
      load();
    } catch (e) {
      setNotice(`运行失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const confirmDraft = async (tc) => {
    setBusy(true); setNotice("");
    try {
      await atp.testCases.confirmExecSteps(tc.id);
      setNotice("已确认，草稿转为可执行。");
      await load();
    } catch (e) { setNotice(`确认失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  const exportSteps = async (tc) => {
    try {
      const data = await atp.testCases.execSteps(tc.id);
      const blob = new Blob([JSON.stringify({
        title: tc.title, case_type: "API", exec_source: data.exec_source, steps: data.steps || [],
      }, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${tc.title || "api-case"}-requests.json`;
      link.click();
      URL.revokeObjectURL(url);
      setNotice("请求步骤已导出为 JSON。");
    } catch (e) { setNotice(`导出失败：${e.message || e}`); }
  };

  const importSteps = async () => {
    if (!importJson) return;
    setBusy(true); setNotice("");
    try {
      const parsed = JSON.parse(importJson.text);
      const steps = parsed.steps || parsed;
      const requests = Array.isArray(steps) ? steps : (steps?.requests || []);
      if (!requests.length) throw new Error("JSON 里没有 requests 数组");
      await atp.testCases.saveExecSteps(importJson.caseId, { requests }, "MANUAL");
      setImportJson(null);
      setNotice("请求步骤已导入，状态更新为可执行。");
      await load();
    } catch (e) { setNotice(`导入失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  const removeCase = async () => {
    const target = confirmDelete;
    setConfirmDelete(null);
    try {
      await atp.testCases.remove(target.id);
      setNotice("已删除用例。");
      await load();
    } catch (e) { setNotice(`删除失败：${e.message || e}`); }
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="api" />;

  return (
    <>
      <PageHeader
        title="API 用例"
        subtitle="结构化请求用例：页内直接运行（不启动浏览器）；也可从接口文档按契约生成待确认草稿。"
        actions={
          <button className="btn-primary" disabled={busy}
                  onClick={() => setNewForm({ title: "" })}>+ 新建 API 用例</button>
        }
      />

      <div style={{ display: "flex", gap: "4px", borderBottom: "1px solid var(--c-border-soft)", marginBottom: "14px" }}>
        <TabButton active={tab === "cases"} onClick={() => setTab("cases")}>API 用例（{stats.total}）</TabButton>
        <TabButton active={tab === "specs"} onClick={() => setTab("specs")}>接口文档</TabButton>
      </div>

      {error && <ErrorMessage message={error} onRetry={load} />}
      {notice && (
        <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                      background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{notice}</div>
      )}

      {tab === "specs" ? (
        <ApiSpecsPanel onGenerated={() => { setTab("cases"); load(); }} />
      ) : (
        <>
          <div className="card" style={{ marginBottom: "14px", display: "flex", gap: "10px",
                                         alignItems: "center", flexWrap: "wrap" }}>
            <input style={{ ...inputStyle, maxWidth: "280px" }} placeholder="搜索用例名称…"
                   value={keyword} onChange={(e) => setKeyword(e.target.value)} />
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}
                    style={{ ...inputStyle, maxWidth: "160px" }}>
              <option value="">全部状态</option>
              {Object.entries(AUTO_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <span style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
              共 {stats.total} 条 · 可执行 {stats.ready} · 待确认 {stats.pending}
            </span>
            <span style={{ marginLeft: "auto" }}>
              <button className="btn-sm" onClick={load}>刷新</button>
            </span>
          </div>

          {newForm && (
            <div className="card" style={{ marginBottom: "16px" }}>
              <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "12px" }}>新建 API 用例</h3>
              <input style={{ ...inputStyle, marginBottom: "10px" }} placeholder="用例名称，如「查询订单详情」"
                     value={newForm.title} onChange={(e) => setNewForm({ title: e.target.value })} />
              <div style={{ display: "flex", gap: "10px" }}>
                <button className="btn-primary" disabled={busy} onClick={createCase}>创建</button>
                <button className="btn-sm" onClick={() => setNewForm(null)}>取消</button>
              </div>
            </div>
          )}

          {loading && !cases.length ? <LoadingSpinner /> : cases.length === 0 ? (
            <EmptyState message="还没有 API 用例——可手动新建填写请求，或在「接口文档」Tab 里按契约生成"
                        icon="api" action="去接口文档" onAction={() => setTab("specs")} />
          ) : (
            <div className="card" style={{ overflow: "hidden", padding: 0 }}>
              <div className="folder-row head" style={{ gridTemplateColumns: "1fr 80px 90px 130px 120px", padding: "12px 16px" }}>
                <span>名称</span><span>请求数</span><span>状态</span><span>最近执行</span><span>上次结果</span>
              </div>
              {cases.map((tc) => {
                const run = runResults[tc.id];
                return (
                  <div key={tc.id}>
                    <div className="folder-row"
                         style={{ gridTemplateColumns: "1fr 80px 90px 130px 120px", cursor: "pointer" }}
                         onClick={() => setExpanded(expanded === tc.id ? "" : tc.id)}>
                      <span style={{ fontSize: "13px", fontWeight: 500 }}>{tc.title}</span>
                      <span style={{ fontSize: "12px", fontFamily: "monospace" }}>{tc.step_count || 0}</span>
                      <StatusBadge status={tc.automation_status} labels={AUTO_LABELS} />
                      <span style={{ fontSize: "11px", color: "var(--c-text-4)" }}>
                        {(tc.last_result?.created_at || "").slice(0, 19) || "—"}
                      </span>
                      <span>
                        {tc.last_result?.status
                          ? <StatusBadge status={tc.last_result.status} />
                          : <span style={{ fontSize: "11px", color: "var(--c-text-4)" }}>未执行</span>}
                      </span>
                    </div>
                    {expanded === tc.id && (
                      <div style={{ padding: "12px 16px 16px", borderTop: "1px solid var(--c-border-soft)",
                                    background: "rgba(var(--c-deep-rgb),0.3)" }}>
                        <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginBottom: "10px" }}>
                          来源：{tc.exec_source === "AI_DRAFT" ? "AI 草稿（契约推断）"
                            : tc.exec_source === "API_CONTRACT" ? "接口契约" : tc.exec_source ? "手工填写" : "—"}
                        </div>
                        <div style={{ display: "flex", gap: "8px", flexWrap: "wrap", marginBottom: "10px" }}>
                          <button className="btn-sm" onClick={() => setEditor(tc)}>编辑请求步骤</button>
                          {tc.automation_status === "PENDING_CONFIRM" && (
                            <button className="btn-sm" disabled={busy} onClick={() => confirmDraft(tc)}
                                    style={{ color: "var(--c-warn)", borderColor: "rgba(var(--c-warn-rgb),0.4)" }}>
                              确认草稿为可执行
                            </button>
                          )}
                          {(tc.automation_status === "READY" || tc.automation_status === "VERIFIED"
                            || tc.automation_status === "FAILED") && (
                            <button className="btn-sm" disabled={busy} onClick={() => runCase(tc)}>
                              {busy ? "运行中…" : "运行"}
                            </button>
                          )}
                          <button className="btn-sm" onClick={() => exportSteps(tc)}>导出请求</button>
                          <button className="btn-sm" onClick={() => setImportJson({ caseId: tc.id, text: "" })}>导入请求</button>
                          <button className="btn-sm" style={{ color: "var(--c-bad-soft)", borderColor: "rgba(var(--c-bad-strong-rgb),0.4)" }}
                                  onClick={() => setConfirmDelete(tc)}>删除</button>
                        </div>
                        {run && (
                          <div style={{ padding: "10px 12px", borderRadius: "10px",
                                        background: "rgba(var(--c-deep-rgb),0.5)" }}>
                            <div style={{ fontSize: "12px", marginBottom: "4px" }}>
                              运行结果：<StatusBadge status={run.run?.status || "UNKNOWN"} />
                              <span style={{ marginLeft: "8px", color: "var(--c-text-4)" }}>{run.run?.id?.slice(0, 8)}</span>
                            </div>
                            {(run.results || []).map((r) => (
                              <StepTable key={r.id} steps={r.step_results} />
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {editor && (
        <ApiStepEditor
          tc={editor} projectId={currentProject}
          onClose={() => setEditor(null)}
          onSaved={() => { setEditor(null); load(); }}
        />
      )}

      {importJson && (
        <div className="modal-overlay" style={{ zIndex: 320 }} onClick={() => setImportJson(null)}>
          <div className="modal" style={{ width: "min(720px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0, fontSize: "16px" }}>导入请求步骤 JSON</h3>
            <p style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
              粘贴由「导出请求」得到的 JSON（{"{ \"steps\": { \"requests\": [...] } }"} 或请求数组）。
            </p>
            <textarea value={importJson.text} rows={14}
                      onChange={(e) => setImportJson({ ...importJson, text: e.target.value })}
                      style={{ ...inputStyle, fontFamily: "monospace", resize: "vertical" }} />
            <div style={{ display: "flex", gap: "8px", justifyContent: "flex-end", marginTop: "12px" }}>
              <button className="btn-sm" onClick={() => setImportJson(null)}>取消</button>
              <button className="btn-primary" disabled={busy || !importJson.text.trim()} onClick={importSteps}>导入</button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={!!confirmDelete}
        title="删除 API 用例"
        message={`确定删除「${confirmDelete?.title || ""}」？请求步骤会一起删除。`}
        onCancel={() => setConfirmDelete(null)}
        onConfirm={removeCase}
      />
    </>
  );
}

/** API 请求步骤编辑器：直接编辑 requests JSON（method/path/headers/body/expect）。 */
function ApiStepEditor({ tc, projectId, onClose, onSaved }) {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    atp.testCases.execSteps(tc.id).then((data) => {
      if (!alive) return;
      const requests = Array.isArray(data.steps) ? data.steps : (data.steps?.requests || []);
      setText(JSON.stringify({ requests }, null, 2));
      setStatus(data.automation_status || "");
    }).catch((e) => { if (alive) setErr(e.message || String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [tc.id]);

  const save = async () => {
    setBusy(true); setErr("");
    try {
      const parsed = JSON.parse(text);
      const requests = Array.isArray(parsed) ? parsed : (parsed.requests || []);
      const result = await atp.testCases.saveExecSteps(tc.id, { requests }, "MANUAL");
      setStatus(result.automation_status);
      onSaved?.();
    } catch (e) { setErr(`保存失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  return (
    <div className="modal-overlay" style={{ zIndex: 320 }} onClick={onClose}>
      <div className="modal" style={{ width: "min(760px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10 }}>
          <h3 style={{ margin: 0, flex: 1, fontSize: "16px" }}>请求步骤 · {tc.title}</h3>
          <StatusBadge status={status} labels={AUTO_LABELS} />
        </div>
        <p style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
          结构化请求是这条 API 用例的唯一执行源。每项含 method / path（必须以 / 开头）/ 可选 headers、body、
          expect（如 {"{ \"status\": 200, \"contains\": \"ok\" }"}）。
        </p>
        {loading ? <LoadingSpinner /> : (
          <textarea value={text} rows={18} onChange={(e) => setText(e.target.value)}
                    style={{ ...inputStyle, fontFamily: "monospace", resize: "vertical" }} />
        )}
        {err && <ErrorMessage message={err} />}
        <div style={{ display: "flex", gap: "8px", justifyContent: "flex-end", marginTop: "12px" }}>
          <button className="btn-sm" onClick={onClose} disabled={busy}>关闭</button>
          <button className="btn-primary" onClick={save} disabled={busy || loading}>保存请求步骤</button>
        </div>
      </div>
    </div>
  );
}
