import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { CirclePlay, MonitorCheck, Plus, RefreshCw } from 'lucide-react';
import { Panel, PanelHeading, RowTitle, ScrollTable, SearchField } from '../../components/Workspace.jsx';
import { WebStepsPreview, useCaseSteps } from '../../components/CaseStepsPreview.jsx';
import PaginBar from '../../components/PaginBar.jsx';
import DialogLayer from '../../components/DialogLayer.jsx';
import { useApp } from "../../context/AppContext.jsx";
import * as atp from "../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";

const RecordDialog = React.lazy(() =>
  import("../../components/UiRecordPanel.jsx").then((m) => ({ default: m.RecordDialog })));
const StepEditorDialog = React.lazy(() =>
  import("../../components/UiRecordPanel.jsx").then((m) => ({ default: m.StepEditorDialog })));

// 自动化状态 → 中文标签：与后端状态机同口径
export const AUTO_LABELS = {
  MANUAL_ONLY: "仅人工",
  PENDING_CONFIRM: "待确认",
  READY: "可执行",
  VERIFIED: "已验证",
  FAILED: "失败",
};

const inputStyle = {
  width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)",
  color: "var(--c-text)", padding: "10px 14px", borderRadius: "10px", fontSize: "13px", outline: "none",
};

/**
 * WebUI 用例页：录制的浏览器用例。
 * 录制即建用例（填名称与地址就自动建一条），录制结束步骤写入该用例。
 */
export default function TestWebCases() {
  const { currentProject } = useApp();
  const navigate = useNavigate();
  const { state: intent } = useLocation();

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
  const [selected, setSelected] = useState([]);
  const [catalog, setCatalog] = useState([]);
  const [elements, setElements] = useState([]);
  const [connectors, setConnectors] = useState(null);
  const [stepEditor, setStepEditor] = useState(null);
  const [recordCase, setRecordCase] = useState(null);
  const [newForm, setNewForm] = useState(() => intent?.create ? { title: '', record: intent.create === 'record' } : null);
  const [confirmDelete, setConfirmDelete] = useState(null);
  const [showElements, setShowElements] = useState(false);
  const [importJson, setImportJson] = useState(null);

  const load = useCallback(async () => {
    if (!currentProject) return;
    const request = ++listSequence.current;
    setLoading(true);
    setError("");
    try {
      const data = await atp.testCases.list(currentProject, {
        kind: "web", keyword, status: statusFilter, page, page_size: pageSize,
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
  useEffect(() => { setExpanded(""); setSelected([]); }, [currentProject]);

  // 录制面板与步骤编辑器共用的动作目录 + 元素库
  const loadAssets = useCallback(async () => {
    if (!currentProject) return;
    atp.uiFlows.actions().then((d) => setCatalog(d.actions || [])).catch(() => setCatalog([]));
    atp.uiLibrary.elements(currentProject, { status: "ACTIVE" })
      .then((d) => setElements(Array.isArray(d) ? d : (d.items || [])))
      .catch(() => setElements([]));
    atp.uiFlows.connectors(currentProject).then(setConnectors).catch(() => setConnectors(null));
  }, [currentProject]);
  useEffect(() => { loadAssets(); }, [loadAssets]);

  const createCase = async () => {
    if (!newForm) return;
    if (!newForm.title.trim()) { setNotice("请填写用例名称"); return; }
    setBusy(true); setNotice("");
    try {
      const created = await atp.testCases.create({
        project_id: currentProject, kind: "web", title: newForm.title.trim(),
      });
      setNewForm(null);
      setNotice(`已创建 WebUI 用例「${created.title}」；点「录制」录一段操作，或用「执行步骤」手工编排。`);
      await load();
    } catch (e) {
      setNotice(`创建失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const debugRun = async (tc) => {
    setBusy(true); setNotice("");
    try {
      await atp.testCases.debugRun(currentProject, tc.id, `调试 ${tc.title}`);
      navigate(`/atp/debug?case_id=${encodeURIComponent(tc.id)}`);
    } catch (e) {
      setNotice(`调试运行启动失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const batchDebug = async () => {
    if (!selected.length) return;
    setBusy(true); setNotice("");
    try {
      const run = await atp.testRuns.create({
        project_id: currentProject, case_ids: selected,
        name: `批量调试 ${new Date().toLocaleString()}`, debug: false,
      });
      setNotice(`已启动批量调试（${selected.length} 条，run ${run.id.slice(0, 8)}），可在「执行管理」查看进度。`);
      setSelected([]);
    } catch (e) {
      setNotice(`批量调试失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const addToScenario = async (tc) => {
    setBusy(true); setNotice("");
    try {
      const list = await atp.scenarios.list(currentProject);
      const items = list.items || [];
      let target = items[0];
      if (!target) {
        target = await atp.scenarios.create({
          project_id: currentProject, name: "默认场景",
          description: "由 WebUI 用例页一键创建", case_ids: [],
        });
      }
      const ids = [...(target.case_ids || [])];
      if (ids.includes(tc.id)) { setNotice(`「${tc.title}」已在该场景中。`); return; }
      ids.push(tc.id);
      await atp.scenarios.update(target.id, { case_ids: ids });
      setNotice(`已加入场景「${target.name}」，可在「场景」页调整顺序并整场景执行。`);
    } catch (e) {
      setNotice(`加入场景失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const exportSteps = async (tc) => {
    try {
      const data = await atp.testCases.execSteps(tc.id);
      const blob = new Blob([JSON.stringify({
        title: tc.title, case_type: "WEB", exec_source: data.exec_source,
        steps: data.steps || [],
      }, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${tc.title || "web-case"}-steps.json`;
      link.click();
      URL.revokeObjectURL(url);
      setNotice("执行步骤已导出为 JSON。");
    } catch (e) {
      setNotice(`导出失败：${e.message || e}`);
    }
  };

  const importSteps = async () => {
    if (!importJson) return;
    setBusy(true); setNotice("");
    try {
      const parsed = JSON.parse(importJson.text);
      const steps = Array.isArray(parsed) ? parsed : parsed.steps;
      if (!Array.isArray(steps) || !steps.length) throw new Error("JSON 里没有 steps 数组");
      await atp.testCases.saveExecSteps(importJson.caseId, steps, "MANUAL");
      setImportJson(null);
      setNotice("执行步骤已导入，状态更新为可执行。");
      await load();
    } catch (e) {
      setNotice(`导入失败：${e.message || e}`);
    } finally { setBusy(false); }
  };

  const renameCase = async (tc) => {
    const title = window.prompt("新的用例名称", tc.title);
    if (!title || !title.trim() || title === tc.title) return;
    try {
      await atp.testCases.update(tc.id, { title: title.trim() });
      setNotice("已重命名。");
      await load();
    } catch (e) { setNotice(`重命名失败：${e.message || e}`); }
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

  const stats = useMemo(() => {
    const count = (s) => cases.filter((c) => c.automation_status === s).length;
    return { total: cases.length, ready: count("READY") + count("VERIFIED"), pending: count("PENDING_CONFIRM") };
  }, [cases]);

  const testCase = cases.find(item => item.id === expanded) || cases[0];
  const preview = useCaseSteps(testCase);
  const filters = (
      <div className="ui-toolbar">
        <SearchField value={keyword} onChange={value => { setKeyword(value); setPage(1); }} placeholder="搜索用例名称…" />
        <select aria-label="自动化状态" value={statusFilter} onChange={event => { setStatusFilter(event.target.value); setPage(1); }}>
          <option value="">全部状态</option>
          {Object.entries(AUTO_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <div className="ui-actions ui-toolbar-end">
          {selected.length > 0 && <button className="ui-button" disabled={busy} onClick={batchDebug}>批量调试运行（{selected.length}）</button>}
          <button className="ui-button" onClick={() => setShowElements(true)}>元素库</button>
          <button className="ui-button ui-icon-button" onClick={load} aria-label="刷新用例"><RefreshCw size={16} /></button>
        </div>
      </div>
  );
  if (!currentProject) return <><PageHeader title="WebUI 用例" /><Panel><EmptyState message="请先选择一个项目" icon="videocam" /></Panel></>;

  return (
    <>
      <PageHeader
        title="WebUI 用例"
        subtitle="录制、编辑并调试浏览器测试用例。"
        actions={<>
          <button className="ui-button" disabled={busy} onClick={() => setNewForm({ title: '' })}><Plus size={16} aria-hidden="true" />新建用例</button>
          <button className="btn-primary" disabled={busy} onClick={() => setNewForm({ title: '', record: true })}><CirclePlay size={17} aria-hidden="true" />录制用例</button>
        </>}
      />

      {error && <ErrorMessage message={error} onRetry={load} />}
      {notice && (
        <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                      background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{notice}</div>
      )}

      {cases.length === 0 && filters}

      {newForm && (
        <div className="card" style={{ marginBottom: "16px" }}>
          <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "12px" }}>
            {newForm.record ? "录制新用例" : "新建 WebUI 用例"}
          </h3>
          <input style={{ ...inputStyle, marginBottom: "10px" }} placeholder="用例名称，如「登录流程」"
                 value={newForm.title} onChange={(e) => setNewForm({ ...newForm, title: e.target.value })} />
          {newForm.record ? (
            <>
              <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginBottom: "10px" }}>
                点「开始录制」会自动创建这条用例并弹出 Chromium；录完停止保存，步骤直接写进该用例。
              </div>
              <div style={{ display: "flex", gap: "10px" }}>
                <button className="btn-primary" disabled={busy || !newForm.title.trim()}
                        onClick={async () => {
                          if (!newForm.title.trim()) { setNotice("请填写用例名称"); return; }
                          setBusy(true);
                          try {
                            const created = await atp.testCases.create({
                              project_id: currentProject, kind: "web", title: newForm.title.trim(),
                            });
                            setNewForm(null);
                            await load();
                            setRecordCase(created);
                          } catch (e) {
                            setNotice(`创建失败：${e.message || e}`);
                          } finally { setBusy(false); }
                        }}>
                  创建并开始录制
                </button>
                <button className="btn-sm" onClick={() => setNewForm(null)}>取消</button>
              </div>
            </>
          ) : (
            <div style={{ display: "flex", gap: "10px" }}>
              <button className="btn-primary" disabled={busy} onClick={createCase}>创建</button>
              <button className="btn-sm" onClick={() => setNewForm(null)}>取消</button>
            </div>
          )}
        </div>
      )}

      {loading && !cases.length ? <LoadingSpinner /> : cases.length === 0 ? (
        <EmptyState message="还没有 WebUI 用例——点「录制」录一段操作，或「新建用例」后手工编排执行步骤"
                    icon="videocam" action="录制" onAction={() => setNewForm({ title: "", record: true })} />
      ) : (
        <div className="ui-grid case-workspace web-case-workspace">
          <div className="case-list-column">
            {filters}
            <Panel className="case-list-panel">
            <PanelHeading title="用例列表" actions={<span className="ui-note">本页可执行 {stats.ready} · 待确认 {stats.pending}</span>} />
            <ScrollTable label="WebUI 用例列表"><table className="ui-table case-table"><thead><tr><th aria-label="选择"/><th>用例名称</th><th>步骤</th><th>自动化状态</th><th>最近执行</th><th>上次结果</th></tr></thead><tbody>
              {cases.map(tc => <tr key={tc.id} data-selected={testCase?.id === tc.id} onClick={() => setExpanded(tc.id)}>
                <td onClick={event => event.stopPropagation()}><input type="checkbox" aria-label={`选择 ${tc.title}`} checked={selected.includes(tc.id)} onChange={() => setSelected(items => items.includes(tc.id) ? items.filter(id => id !== tc.id) : [...items, tc.id])} /></td>
                <td><button type="button" className="ui-title-button" onClick={() => setExpanded(tc.id)} aria-pressed={testCase?.id === tc.id}><RowTitle title={tc.title} icon={MonitorCheck} description={tc.exec_source === 'RECORDED' ? '浏览器录制' : tc.exec_source === 'AI_DRAFT' ? 'AI 草稿' : 'WebUI 用例'}/></button></td>
                <td>{tc.step_count || 0}</td><td><StatusBadge status={tc.automation_status} labels={AUTO_LABELS} /></td>
                <td>{tc.last_result?.created_at ? new Date(tc.last_result.created_at).toLocaleString() : '—'}</td>
                <td>{tc.last_result?.status ? <StatusBadge status={tc.last_result.status} /> : '未执行'}</td>
              </tr>)}
            </tbody></table></ScrollTable>
            <PaginBar total={total} page={page} pageSize={pageSize} onPage={setPage} onPageSize={setPageSize} unit="条" />
            </Panel>
          </div>
          {testCase && <Panel className="case-detail">
            <div className="case-detail-kicker"><span className="ui-pill" data-tone="gray">WebUI 用例</span><StatusBadge status={testCase.automation_status} labels={AUTO_LABELS} /></div>
            <h2>{testCase.title}</h2><p className="ui-note">{testCase.exec_source === 'RECORDED' ? '浏览器录制' : testCase.exec_source === 'AI_DRAFT' ? 'AI 草稿' : '手工编排'} · {currentProject}</p>
            <hr className="ui-divider"/><PanelHeading title="执行步骤" actions={<span className="ui-note">{testCase.step_count || 0} 步{preview.steps.length > 4 && ' · 展示前 4 步'}</span>} />
            <WebStepsPreview preview={preview} catalog={catalog} />
            <div className="ui-actions case-edit-actions"><button className="ui-button ui-button-soft" onClick={() => setStepEditor(testCase)}>{testCase.automation_status === 'PENDING_CONFIRM' ? '审阅并确认草稿' : '编辑执行步骤'}</button></div>
            <hr className="ui-divider"/><PanelHeading title="最近执行" description={testCase.last_result?.created_at ? new Date(testCase.last_result.created_at).toLocaleString() : '暂无执行记录'} />
            <div className="ui-actions">
              {['READY','VERIFIED','FAILED'].includes(testCase.automation_status) && <button className="ui-button ui-button-ink" disabled={busy} onClick={() => debugRun(testCase)}><CirclePlay size={16} aria-hidden="true" />调试运行</button>}
              <button className="ui-button" disabled={busy} onClick={() => setRecordCase(testCase)}>{testCase.step_count ? '重新录制' : '录制用例'}</button>
              <button className="ui-button" disabled={busy} onClick={() => addToScenario(testCase)}>加入场景</button>
            </div>
            <details className="case-more"><summary>更多操作</summary><div className="ui-actions">
              <button className="btn-sm" onClick={() => exportSteps(testCase)}>导出步骤</button>
              <button className="btn-sm" onClick={() => setImportJson({ caseId: testCase.id, text: '' })}>导入步骤</button>
              <button className="btn-sm" onClick={() => atp.testCases.duplicate(testCase.id).then(() => { setNotice('已复制用例。'); load(); }).catch(error => setNotice(`复制失败：${error.message || error}`))}>复制</button>
              <button className="btn-sm" onClick={() => renameCase(testCase)}>重命名</button>
              <button className="danger-ghost" onClick={() => setConfirmDelete(testCase)}>删除</button>
            </div></details>
          </Panel>}
        </div>
      )}

      {stepEditor && (
        <React.Suspense fallback={null}>
          <StepEditorDialog
            caseId={stepEditor.id} caseTitle={stepEditor.title}
            projectId={currentProject} catalog={catalog} elements={elements}
            onClose={() => setStepEditor(null)}
            onSaved={(result) => {
              setCases((cs) => cs.map((c) => c.id === stepEditor.id
                ? { ...c, automation_status: result.automation_status || c.automation_status } : c));
            }}
          />
        </React.Suspense>
      )}

      {recordCase && (
        <React.Suspense fallback={null}>
          <RecordDialog
            projectId={currentProject} caseId={recordCase.id} caseTitle={recordCase.title}
            catalog={catalog} elements={elements} connectors={connectors}
            onClose={() => { setRecordCase(null); loadAssets(); }}
            onDone={(result) => {
              const title = recordCase.title;
              setRecordCase(null);
              setNotice(`「${title}」已保存 ${result?.step_count ?? 0} 个执行步骤，状态：可执行。`);
              load();
              loadAssets();
            }}
          />
        </React.Suspense>
      )}

      {importJson && (
        <DialogLayer label="导入执行步骤" onDismiss={() => setImportJson(null)}>
          <div className="modal modal-plain" style={{ width: "min(720px, 94vw)" }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0, fontSize: "16px" }}>导入执行步骤 JSON</h3>
            <p style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
              粘贴由「导出步骤」得到的 JSON（或含 steps 数组的对象）。导入后状态更新为可执行。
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

      {showElements && (
        <DialogLayer label="元素库" onDismiss={() => setShowElements(false)}>
          <div className="modal modal-plain" style={{ width: "min(860px, 94vw)", maxHeight: "86vh", overflow: "auto" }}
               onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
              <h3 style={{ margin: 0, flex: 1, fontSize: "16px" }}>元素库（项目级）</h3>
              <button className="btn-sm" onClick={() => { setShowElements(false); loadAssets(); }}>关闭</button>
            </div>
            <p style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
              元素是录制与执行步骤的接地来源：录制时只登记「实际触碰且唯一定位」的元素。
              需要新增或停用时，可在录制面板/执行步骤编辑器里操作。
            </p>
            {elements.length === 0 ? (
              <EmptyState message="还没有元素——录一段操作会自动登记" icon="widgets" />
            ) : (
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px" }}>
                <thead>
                  <tr style={{ color: "var(--c-text-3)", textAlign: "left" }}>
                    <th style={{ padding: "6px 8px" }}>名称</th>
                    <th style={{ padding: "6px 8px" }}>稳定键</th>
                    <th style={{ padding: "6px 8px" }}>选择器</th>
                    <th style={{ padding: "6px 8px" }}>页面</th>
                    <th style={{ padding: "6px 8px" }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {elements.map((el) => (
                    <tr key={el.id} style={{ borderTop: "1px solid var(--c-border-soft)" }}>
                      <td style={{ padding: "6px 8px" }}>{el.name || "—"}</td>
                      <td style={{ padding: "6px 8px", fontFamily: "monospace" }}>{el.stable_key || "—"}</td>
                      <td style={{ padding: "6px 8px", fontFamily: "monospace", wordBreak: "break-all" }}>
                        {el.primary_selector || "—"}
                      </td>
                      <td style={{ padding: "6px 8px", color: "var(--c-text-4)", wordBreak: "break-all" }}>
                        {el.page_url || "—"}
                      </td>
                      <td style={{ padding: "6px 8px" }}>
                        <button className="btn-sm" disabled={busy}
                                onClick={() => atp.uiLibrary.retireElement(el.id)
                                  .then(() => { setNotice("已停用元素。"); loadAssets(); })
                                  .catch((e) => setNotice(`停用失败：${e.message || e}`))}>停用</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </DialogLayer>
      )}

      <ConfirmDialog
        open={!!confirmDelete}
        title="删除 WebUI 用例"
        message={`确定删除「${confirmDelete?.title || ""}」？执行步骤与描述步骤会一起删除，场景中的引用也会被移除。`}
        onCancel={() => setConfirmDelete(null)}
        onConfirm={removeCase}
      />
    </>
  );
}
