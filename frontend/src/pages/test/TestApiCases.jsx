import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../../context/AppContext.jsx";
import * as atp from "../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import { useLocation } from 'react-router-dom';
import { CirclePlay, Code2, RefreshCw } from 'lucide-react';
import { Panel, PanelHeading, RowTitle, ScrollTable, SearchField } from '../../components/Workspace.jsx';
import { ApiStepsPreview, useCaseSteps } from '../../components/CaseStepsPreview.jsx';
import PaginBar from '../../components/PaginBar.jsx';
import DialogLayer from '../../components/DialogLayer.jsx';
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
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
  const { state: intent } = useLocation();
  const { currentProject } = useApp();
  const [tab, setTab] = useState(intent?.create === 'api-spec' ? 'specs' : 'cases');
  const [openImport, setOpenImport] = useState(intent?.create === 'api-spec');

  const [cases, setCases] = useState([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [total, setTotal] = useState(0);
  const listSequence = useRef(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [expanded, setExpanded] = useState("");
  const [runResults, setRunResults] = useState({});
  const [newForm, setNewForm] = useState(intent?.create === 'api' ? { title: '' } : null);
  const [editor, setEditor] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(null);
  const [importJson, setImportJson] = useState(null);

  const load = useCallback(async () => {
    if (!currentProject) return;
    const request = ++listSequence.current;
    setLoading(true);
    setError("");
    try {
      const data = await atp.testCases.list(currentProject, {
        kind: "api", keyword, status: statusFilter, page, page_size: pageSize,
      });
      if (request !== listSequence.current) return;
      const count = data.total ?? (data.items || []).length;
      setTotal(count);
      const lastPage = Math.max(1, Math.ceil(count / pageSize));
      if (page > lastPage) setPage(lastPage);
      setCases(data.items || []);
    } catch (error) {
      if (request === listSequence.current) setError(error.message || String(error));
    } finally {
      if (request === listSequence.current) setLoading(false);
    }
  }, [currentProject, keyword, statusFilter, page, pageSize]);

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

  const testCase = tab === 'cases' ? cases.find(item => item.id === expanded) || cases[0] : undefined;
  const preview = useCaseSteps(testCase);
  const run = testCase ? runResults[testCase.id] : null;
  const filters = (
          <div className="ui-toolbar">
            <SearchField value={keyword} onChange={value => { setKeyword(value); setPage(1); }} placeholder="搜索用例名称…" />
            <select aria-label="自动化状态" value={statusFilter} onChange={event => { setStatusFilter(event.target.value); setPage(1); }}>
              <option value="">全部状态</option>
              {Object.entries(AUTO_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <button className="ui-button ui-icon-button" onClick={load} aria-label="刷新用例"><RefreshCw size={16} /></button>
          </div>
  );
  if (!currentProject) return <><PageHeader title="API 用例" /><Panel><EmptyState message="请先选择一个项目" icon="api" /></Panel></>;

  return (
    <>
      <PageHeader
        title="API 用例"
        subtitle="结构化请求用例：页内直接运行（不启动浏览器）；也可从接口文档按契约生成待确认草稿。"
        actions={
          <button className="btn-primary" disabled={busy}
                  onClick={() => { setTab('cases'); setOpenImport(false); setNewForm({ title: '' }); }}>+ 新建 API 用例</button>
        }
      />

      <div style={{ display: "flex", gap: "4px", borderBottom: "1px solid var(--c-border-soft)", marginBottom: "14px" }}>
        <TabButton active={tab === "cases"} onClick={() => { setTab('cases'); setOpenImport(false); }}>API 用例（{stats.total}）</TabButton>
        <TabButton active={tab === "specs"} onClick={() => setTab("specs")}>接口文档</TabButton>
      </div>

      {error && <ErrorMessage message={error} onRetry={load} />}
      {notice && (
        <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                      background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{notice}</div>
      )}

      {tab === "specs" ? (
        <ApiSpecsPanel initialImport={openImport} onGenerated={() => { setTab('cases'); setOpenImport(false); load(); }} />
      ) : (
        <>
          {cases.length === 0 && filters}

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
            <div className="ui-grid case-workspace api-case-workspace">
              <div className="case-list-column">
                {filters}
                <Panel className="case-list-panel">
                <PanelHeading title="用例列表" actions={<span className="ui-note">本页可执行 {stats.ready} · 待确认 {stats.pending}</span>} />
                <ScrollTable label="API 用例列表"><table className="ui-table case-table"><thead><tr><th>用例名称</th><th>请求</th><th>状态</th></tr></thead><tbody>
                  {cases.map(tc => <tr key={tc.id} data-selected={testCase?.id === tc.id} onClick={() => setExpanded(tc.id)}>
                    <td><button type="button" className="ui-title-button" onClick={() => setExpanded(tc.id)} aria-pressed={testCase?.id === tc.id}><RowTitle title={tc.title} description={tc.last_result?.created_at ? `最近执行：${new Date(tc.last_result.created_at).toLocaleString()}` : '未执行'} icon={Code2} tone="green" /></button></td>
                    <td>{tc.step_count || 0}</td><td><StatusBadge status={tc.automation_status} labels={AUTO_LABELS} /></td>
                  </tr>)}
                </tbody></table></ScrollTable>
                <PaginBar total={total} page={page} pageSize={pageSize} onPage={setPage} onPageSize={setPageSize} unit="条" />
                </Panel>
              </div>
              {testCase && <Panel className="case-detail">
                <PanelHeading title={testCase.title} description={testCase.exec_source === 'AI_DRAFT' ? 'AI 草稿（契约推断）' : testCase.exec_source === 'API_CONTRACT' ? '接口契约' : '手工填写'} actions={['READY','VERIFIED','FAILED'].includes(testCase.automation_status) && <button className="ui-button ui-button-ink" disabled={busy} onClick={() => runCase(testCase)}><CirclePlay size={16} aria-hidden="true" />{busy ? '运行中…' : '运行用例'}</button>} />
                <hr className="ui-divider" />
                <ApiStepsPreview key={testCase.id} preview={preview} />
                <hr className="ui-divider" />
                <PanelHeading title="最近响应" actions={run ? <StatusBadge status={run.run?.status} /> : testCase.last_result?.status ? <StatusBadge status={testCase.last_result.status} /> : null} />
                {run ? (run.results || []).map(result => <div className="api-run-result" key={result.id}>
                  <ScrollTable label="接口执行结果"><StepTable steps={result.step_results} /></ScrollTable>
                  {(result.step_results || []).filter(step => step.response_summary).map((step, index) => <details className="case-more" key={index} open={index === 0}>
                    <summary>第 {step.step_no || index + 1} 步 · HTTP {step.response_summary.status} · {step.response_summary.duration_ms || 0} ms</summary>
                    {step.response_summary.body && <pre className="api-response-body">{String(step.response_summary.body).slice(0, 1000)}</pre>}
                  </details>)}
                </div>) : <p className="ui-note">{testCase.last_result?.created_at ? `上次执行：${new Date(testCase.last_result.created_at).toLocaleString()}。再次运行可查看响应明细。` : '尚未运行此用例。'}</p>}
                <div className="ui-actions case-edit-actions">
                  <button className="ui-button ui-button-soft" onClick={() => setEditor(testCase)}>编辑请求步骤</button>
                  {testCase.automation_status === 'PENDING_CONFIRM' && <button className="ui-button" disabled={busy} onClick={() => confirmDraft(testCase)}>确认草稿为可执行</button>}
                </div>
                <details className="case-more"><summary>更多操作</summary><div className="ui-actions">
                  <button className="btn-sm" onClick={() => exportSteps(testCase)}>导出请求</button>
                  <button className="btn-sm" onClick={() => setImportJson({ caseId: testCase.id, text: '' })}>导入请求</button>
                  <button className="danger-ghost" onClick={() => setConfirmDelete(testCase)}>删除</button>
                </div></details>
              </Panel>}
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
        <DialogLayer label="导入 API 请求" onDismiss={() => setImportJson(null)}>
          <div className="modal modal-plain" style={{ width: "min(720px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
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
        </DialogLayer>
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
    <DialogLayer label="编辑请求步骤" onDismiss={onClose}>
      <div className="modal modal-plain" style={{ width: "min(760px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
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
    </DialogLayer>
  );
}
