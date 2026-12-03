import React, { lazy, Suspense, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { uiFlows, testCases } from "../../api/atp.js";
import ErrorMessage from "../../components/ErrorMessage.jsx";

// CodeMirror 体积较大：只在真正用「粘贴 codegen」回退通道时才加载。
const CodeMirror = lazy(() => import("@uiw/react-codemirror"));
const loadPython = () => import("@codemirror/lang-python").then((m) => m.python);

/** 懒加载 python 语言扩展（CodeMirror 语言包整体后置加载）。 */
function usePythonExtension() {
  const [ext, setExt] = useState(null);
  useEffect(() => {
    let alive = true;
    loadPython().then((p) => { if (alive) setExt(p()); }).catch(() => {});
    return () => { alive = false; };
  }, []);
  return ext ? [ext] : [];
}

const SESSION_STATE_LABEL = {
  STARTING: "正在启动浏览器",
  RECORDING: "录制中",
  PAUSED: "已暂停",
  STOPPING: "正在保存",
  SAVED: "已保存",
  ERROR: "启动失败",
};

const AUTO_LABEL = {
  MANUAL_ONLY: "仅人工",
  PENDING_CONFIRM: "待确认",
  READY: "可执行",
  VERIFIED: "已验证",
};

const REC_UPLOAD_FIELDS = new Set(["request", "capture", "expect", "query"]);

/** 录制面板/编排页共用的步骤参数序列化：JSON 字段保留为对象，避免前端只显示 [object Object]。 */
function normalizeStepPayload(step) {
  const payload = { ...step };
  for (const field of REC_UPLOAD_FIELDS) {
    if (typeof payload[field] === "string" && payload[field].trim()) {
      payload[field] = JSON.parse(payload[field]);
    }
  }
  if (payload.action === "upload_directory_chooser"
      && typeof payload.value === "string" && payload.value.trim().startsWith("[")) {
    payload.value = JSON.parse(payload.value);
  }
  return payload;
}


/**
 * 录制面板：会话绑定到一条用例，操作实时变成该用例的执行步骤。
 * 结束时写入用例（READY），不再产生游离的「流程」记录。
 */
export function RecordDialog({ projectId, caseId, caseTitle, catalog, elements, connectors, onClose, onDone }) {
  const pythonExt = usePythonExtension();
  const [code, setCode] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [session, setSession] = useState(null);
  const [draft, setDraft] = useState({ action: "", value: "" });
  const [editingIndex, setEditingIndex] = useState(-1);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [warnings, setWarnings] = useState([]);
  const [showFallback, setShowFallback] = useState(false);

  // 录制中新触碰到的元素：侧栏插入复杂步骤时可直接选用（按页面+选择器去重）
  const recordingElements = (session?.steps || [])
    .map((step) => step.element)
    .filter((element) => element?.selector)
    .filter((element) => !elements.some((item) => item.primary_selector === element.selector))
    .filter((element, index, all) =>
      all.findIndex((item) => item.selector === element.selector && item.page_url === element.page_url) === index)
    .map((element) => ({
      id: `${element.page_url || ""}:${element.selector}`, stable_key: element.stable_key || "",
      primary_selector: element.selector, page_url: element.page_url,
      name: element.name || element.selector,
    }));

  useEffect(() => {
    if (!session || !["RECORDING", "PAUSED"].includes(session.state)) return undefined;
    let alive = true;
    const timer = window.setInterval(async () => {
      try {
        const next = await uiFlows.session(session.id, projectId);
        if (alive) setSession(next);
      } catch (error) {
        if (alive) setErr(error?.message || "录制状态读取失败");
      }
    }, 1200);
    return () => { alive = false; window.clearInterval(timer); };
  }, [session?.id, session?.state, projectId]);

  async function start() {
    setBusy(true); setErr("");
    try {
      setSession(await uiFlows.startSession({ project_id: projectId, case_id: caseId, base_url: baseUrl }));
    } catch (error) {
      setErr(error?.message || "录制浏览器启动失败");
    } finally { setBusy(false); }
  }

  async function pause() {
    try { setSession(await uiFlows.pauseSession(session.id, projectId)); }
    catch (error) { setErr(error?.message || "操作失败"); }
  }

  async function restart() {
    setBusy(true);
    try {
      await uiFlows.deleteSession(session.id, projectId);
      // 重录 = 丢弃当前会话并从零开始（不清空用例里已保存的步骤，直到停止保存）
      const next = await uiFlows.startSession({
        project_id: projectId, case_id: caseId,
        base_url: baseUrl || session.base_url, reset: true,
      });
      setSession(next); setEditingIndex(-1); setErr("");
    } catch (error) { setErr(error?.message || "重录失败"); }
    finally { setBusy(false); }
  }

  async function stopAndSave() {
    setBusy(true); setErr("");
    try {
      const result = await uiFlows.stopSession(session.id, projectId);
      setWarnings(result.warnings || []);
      setSession(null);
      onDone?.(result);
    } catch (error) { setErr(error?.message || "停止录制失败"); }
    finally { setBusy(false); }
  }

  async function discard() {
    if (session) {
      try { await uiFlows.deleteSession(session.id, projectId); }
      catch (error) { setErr(error?.message || "丢弃录制失败"); return; }
    }
    setSession(null);
    onClose();
  }

  async function addStep() {
    if (!draft.action) { setErr("请先选择动作"); return; }
    try {
      const payload = normalizeStepPayload(draft);
      if (editingIndex >= 0) {
        const steps = [...session.steps];
        steps[editingIndex] = payload;
        setSession(await uiFlows.editSteps(session.id, projectId, steps));
        setEditingIndex(-1);
      } else {
        setSession(await uiFlows.appendStep(session.id, projectId, payload));
      }
      setDraft({ action: "", value: "" });
      setErr("");
    } catch (error) { setErr(error?.message || "添加步骤失败，请检查 JSON 参数"); }
  }

  async function replaceSteps(steps) {
    try { setSession(await uiFlows.editSteps(session.id, projectId, steps)); setErr(""); }
    catch (error) { setErr(error?.message || "修改步骤失败"); }
  }

  async function importCode() {
    setBusy(true); setErr(""); setWarnings([]);
    try {
      const res = await uiFlows.importCode({ project_id: projectId, case_id: caseId, code });
      setWarnings(res.warnings || []);
      onDone?.(res);
    } catch (error) { setErr(error?.message || "录制代码解析失败"); }
    finally { setBusy(false); }
  }

  return (
    <div className="modal-overlay" style={{ zIndex: 300 }} onClick={discard}>
      <div className="modal rec-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span className="mi" style={{ color: "var(--c-primary)", fontSize: 18 }}>radio_button_checked</span>
          <span style={{ flex: 1 }}>录制到用例</span>
          {session && (
            <span className={`tag ${session.state === "PAUSED" ? "warn" : "info"}`} style={{ fontSize: 11 }}>
              {SESSION_STATE_LABEL[session.state] || session.state}
            </span>
          )}
        </div>

        <div className="modal-body rec-scroll">
          <div className="rec-target">
            <span className="mi" style={{ fontSize: 14 }}>list_alt</span>
            <span className="rec-target-label">目标用例</span>
            <span className="rec-target-name">{caseTitle || caseId}</span>
          </div>

          {!session ? (
            <div className="rec-form">
              <label className="rec-field">
                <span>被测地址</span>
                <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="留空则使用项目测试环境地址" />
              </label>
              <p className="rec-intro" style={{ margin: 0 }}>
                点击「开始录制」后会弹出独立 Chromium 浏览器。你在页面里的操作会实时变成这条用例的执行步骤，
                结束时直接保存为可执行用例（无需再编译脚本）。
              </p>
            </div>
          ) : (
            <>
              <div className="rec-status">
                <span className={`rec-dot${session.state === "PAUSED" ? " paused" : ""}`} />
                <span>{SESSION_STATE_LABEL[session.state] || session.state}</span>
                <span className="muted">· {session.steps.length} 步</span>
                <span className="rec-url" style={{ flex: 1 }} title={session.current_url}>{session.current_url || session.base_url}</span>
              </div>
              <div className="rec-toolbar">
                <button className="btn-sm" onClick={pause} disabled={busy}>
                  {session.state === "PAUSED" ? "继续录制" : "暂停录制"}
                </button>
                <button className="btn-sm" onClick={restart} disabled={busy}>重录</button>
                <span className="rec-hint" style={{ alignSelf: "center" }}>
                  步骤可在右侧排序、删除；复杂步骤在下方插入。
                </span>
              </div>

              {session.steps.length === 0 ? (
                <div className="rec-empty">还没有捕获到步骤。请在弹出的浏览器里操作被测页面。</div>
              ) : (
                <div className="rec-steps">
                  {session.steps.map((step, index) => {
                    const label = catalog.find((item) => item.action === step.action)?.label || step.action;
                    const target = (step.element || {}).name || (step.element || {}).selector
                      || step.value || step.expected || step.sql || "";
                    return (
                      <div key={index} className="rec-step">
                        <span className="rec-step-no">{index + 1}</span>
                        <span style={{ minWidth: 0 }}>
                          <div className="rec-step-name">
                            {label}
                            {(step.element || {}).unbound && <span className="tag warn" style={{ fontSize: 10, marginLeft: 6 }}>待绑定</span>}
                          </div>
                          <div className="rec-step-target">{String(target).slice(0, 120) || "—"}</div>
                        </span>
                        <span className="rec-step-ops">
                          <button className="btn-sm" disabled={!index} title="上移"
                            onClick={() => { const next = [...session.steps]; [next[index - 1], next[index]] = [next[index], next[index - 1]]; replaceSteps(next); }}>↑</button>
                          <button className="btn-sm" disabled={index === session.steps.length - 1} title="下移"
                            onClick={() => { const next = [...session.steps]; [next[index + 1], next[index]] = [next[index], next[index + 1]]; replaceSteps(next); }}>↓</button>
                          <button className="btn-sm" title="编辑" onClick={() => { setEditingIndex(index); setDraft(normalizeStepPayload(step)); }}>编辑</button>
                          <button className="btn-sm" title="删除"
                            onClick={() => replaceSteps(session.steps.filter((_, position) => position !== index))}>删</button>
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}

              <div className="rec-compose">
                <h4>{editingIndex >= 0 ? `编辑第 ${editingIndex + 1} 步` : "插入复杂步骤"}</h4>
                <span className="rec-hint">
                  断言、API、DB、文件、验证码等无法从鼠标操作推断的步骤在此添加。
                  DB：{connectors?.db ? "已配置" : "待配置"}；ESMS、邮件、滑块未配置时执行会阻塞，不会判通过。
                </span>
                <select value={draft.action} onChange={(e) => setDraft({ action: e.target.value })}>
                  <option value="" disabled>选择动作…</option>
                  {catalog.map((item) => <option key={item.action} value={item.action}>{item.category} · {item.label}</option>)}
                </select>
                <ActionFields step={draft} spec={catalog.find((item) => item.action === draft.action)}
                  elements={[...elements, ...recordingElements]}
                  projectId={projectId} onUploadError={setErr}
                  onChange={(patch) => setDraft((previous) => ({ ...previous, ...patch }))} />
                <div style={{ display: "flex", gap: 8 }}>
                  <button className="btn-sm" onClick={addStep}>
                    {editingIndex >= 0 ? "保存该步骤" : "+ 添加到末尾"}
                  </button>
                  {editingIndex >= 0 && (
                    <button className="btn-sm" onClick={() => { setEditingIndex(-1); setDraft({ action: "", value: "" }); }}>取消编辑</button>
                  )}
                </div>
              </div>
            </>
          )}

          <details open={showFallback} onToggle={(e) => setShowFallback(e.target.open)}>
            <summary className="rec-hint" style={{ cursor: "pointer" }}>回退通道：粘贴 Playwright codegen 产物</summary>
            <p className="rec-hint" style={{ marginTop: 8 }}>
              如果录制浏览器无法启动，可在本地运行 <code>playwright codegen &lt;项目地址&gt;</code> 后粘贴代码，解析结果同样写入这条用例。
            </p>
            <Suspense fallback={<div className="muted">编辑器加载中…</div>}>
              <CodeMirror value={code} theme="dark" minHeight="160px" extensions={[pythonExt]} onChange={setCode} />
            </Suspense>
            <button className="btn-sm" onClick={importCode} disabled={busy || !code.trim()}
                    style={{ marginTop: 8 }}>导入到该用例</button>
          </details>

          {err && (
            <div className="rec-error">
              <strong>录制未能完成</strong>
              <div style={{ marginTop: 4 }}>{err}</div>
              {!session && (
                <div className="rec-hint" style={{ marginTop: 6, color: "inherit" }}>
                  常见原因：① 后端未用 <code>start.bat</code> / <code>run.py</code> 启动（<code>--reload</code> 可能导致事件循环不支持子进程）；
                  ② 未安装 Chromium（<code>playwright install chromium</code>）；③ 后端机器没有图形桌面。
                </div>
              )}
            </div>
          )}
          {warnings.map((w) => <p key={w} className="rec-warn">{w}</p>)}
        </div>

        <div className="modal-foot">
          <span className="modal-foot-info">
            {session ? "停止并保存后，这些步骤直接成为该用例的执行步骤。" : "录制产物直接写入用例，可在用例里继续编辑。"}
          </span>
          <button className="btn-sm" onClick={discard} disabled={busy}>关闭</button>
          {!session ? (
            <button className="btn-primary" onClick={start} disabled={busy}>
              {busy ? "启动中…" : "开始录制"}
            </button>
          ) : (
            <button className="btn-primary" onClick={stopAndSave} disabled={busy || !session.steps.length}>
              {busy ? "保存中…" : "停止并保存"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * 执行步骤编辑器：查看/增删/排序/编辑一条用例的执行步骤（唯一执行源）。
 * 同时承载 AI 草稿确认门与调试运行入口。
 */
export function StepEditorDialog({ caseId, caseTitle, projectId, catalog, elements, onClose, onSaved }) {
  const navigate = useNavigate();
  const [steps, setSteps] = useState([]);
  const [status, setStatus] = useState("");
  const [source, setSource] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [draft, setDraft] = useState({ action: "", value: "" });
  const [editingIndex, setEditingIndex] = useState(-1);
  const [instruction, setInstruction] = useState("");
  const [drafting, setDrafting] = useState(false);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    testCases.execSteps(caseId).then((data) => {
      if (!alive) return;
      const loaded = Array.isArray(data.steps) ? data.steps : (data.steps?.requests || []);
      setSteps(loaded);
      setStatus(data.automation_status || "");
      setSource(data.exec_source || "");
    }).catch((e) => { if (alive) setErr(e?.message || String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [caseId]);

  async function save(nextSteps = steps) {
    setBusy(true); setErr(""); setMsg("");
    try {
      const result = await testCases.saveExecSteps(caseId, nextSteps, "MANUAL");
      setStatus(result.automation_status || "READY");
      setSource(result.exec_source || "MANUAL");
      setMsg(`已保存 ${result.step_count} 个执行步骤`);
      onSaved?.(result);
    } catch (e) { setErr(e?.message || "保存失败"); }
    finally { setBusy(false); }
  }

  async function confirmDraft() {
    setBusy(true); setErr(""); setMsg("");
    try {
      const result = await testCases.confirmExecSteps(caseId);
      setStatus(result.automation_status || "READY");
      setMsg("已确认，草稿转为可执行");
      onSaved?.(result);
    } catch (e) { setErr(e?.message || "确认失败"); }
    finally { setBusy(false); }
  }

  async function clearSteps() {
    setBusy(true); setErr(""); setMsg("");
    try {
      await testCases.clearExecSteps(caseId);
      setSteps([]); setStatus("MANUAL_ONLY"); setSource("");
      setMsg("已清除执行步骤，该用例回退为仅人工");
      onSaved?.({ automation_status: "MANUAL_ONLY" });
    } catch (e) { setErr(e?.message || "清除失败"); }
    finally { setBusy(false); }
  }

  async function draftFromText() {
    if (!instruction.trim()) { setErr("请先描述这条用例要做什么"); return; }
    setDrafting(true); setErr(""); setMsg("");
    try {
      const result = await testCases.draftSteps(caseId, instruction);
      const generated = result.steps || [];
      setSteps(generated);
      setStatus("PENDING_CONFIRM");
      setSource("AI_DRAFT");
      setMsg(`已生成 ${generated.length} 步草稿${result.unbound_count ? `（${result.unbound_count} 步元素未接地，需人工选择元素）` : ""}。确认后才会变成可执行。`);
    } catch (e) { setErr(e?.message || "草稿生成失败"); }
    finally { setDrafting(false); }
  }

  function addStep() {
    if (!draft.action) { setErr("请先选择动作"); return; }
    let payload;
    try { payload = normalizeStepPayload(draft); }
    catch { setErr("JSON 参数不合法"); return; }
    const next = [...steps];
    if (editingIndex >= 0) next[editingIndex] = payload;
    else next.push(payload);
    setSteps(next.map((item, index) => ({ ...item, step_no: index + 1 })));
    setEditingIndex(-1);
    setDraft({ action: "", value: "" });
    setErr("");
  }

  function move(index, delta) {
    const next = [...steps];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    setSteps(next.map((item, position) => ({ ...item, step_no: position + 1 })));
  }

  if (loading) return null;

  return (
    <div className="modal-overlay" style={{ zIndex: 300 }} onClick={onClose}>
      <div className="modal rec-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span className="mi" style={{ color: "var(--c-primary)", fontSize: 18 }}>account_tree</span>
          <span style={{ flex: 1 }}>执行步骤 · {caseTitle || caseId}</span>
          <span className={`tag ${status === "READY" || status === "VERIFIED" ? "info" : "warn"}`} style={{ fontSize: 11 }}>
            {AUTO_LABEL[status] || status || "仅人工"}
          </span>
        </div>

        <div className="modal-body rec-scroll">
          <p className="rec-intro" style={{ margin: 0 }}>
            执行步骤是这条用例**唯一的执行源**：录制或这里手工编排的步骤会真实执行；
            AI 生成的草稿必须先「确认」才能执行。
          </p>
          {source && <p className="rec-hint" style={{ margin: 0 }}>来源：{source === "RECORDED" ? "录制" : source === "AI_DRAFT" ? "AI 草稿" : source === "API_CONTRACT" ? "接口契约" : "手工编排"}</p>}

          {steps.length === 0 ? (
            <div className="rec-empty">
              还没有执行步骤。可以用上方「录制」按钮录一段，或在下方手工插入步骤。
            </div>
          ) : (
            <div className="rec-steps">
              {steps.map((step, index) => {
                const label = catalog.find((item) => item.action === step.action)?.label || step.action || step.method;
                const target = (step.element || {}).name || (step.element || {}).selector
                  || step.value || step.expected || step.sql || step.path || "";
                return (
                  <div key={index} className="rec-step">
                    <span className="rec-step-no">{index + 1}</span>
                    <span style={{ minWidth: 0 }}>
                      <div className="rec-step-name">
                        {label}
                        {(step.element || {}).unbound && <span className="tag warn" style={{ fontSize: 10, marginLeft: 6 }}>待绑定</span>}
                      </div>
                      <div className="rec-step-target">{String(target).slice(0, 140) || "—"}</div>
                    </span>
                    <span className="rec-step-ops">
                      <button className="btn-sm" disabled={!index} onClick={() => move(index, -1)}>↑</button>
                      <button className="btn-sm" disabled={index === steps.length - 1} onClick={() => move(index, 1)}>↓</button>
                      <button className="btn-sm" onClick={() => { setEditingIndex(index); setDraft(normalizeStepPayload(step)); }}>编辑</button>
                      <button className="btn-sm"
                        onClick={() => setSteps(steps.filter((_, position) => position !== index).map((item, position) => ({ ...item, step_no: position + 1 })))}>删</button>
                    </span>
                  </div>
                );
              })}
            </div>
          )}

          {status === "MANUAL_ONLY" && (
            <div className="rec-compose">
              <h4>一句话生成草稿（AI 产物需确认）</h4>
              <span className="rec-hint">元素只能引用元素库里已有的条目；未命中会标记待绑定，由你人工选择。</span>
              <input value={instruction} onChange={(e) => setInstruction(e.target.value)}
                     placeholder="例如：打开投放概览，输入账号后点击查询" />
              <button className="btn-sm" onClick={draftFromText} disabled={drafting}>
                {drafting ? "生成中…" : "生成步骤草稿"}
              </button>
            </div>
          )}

          <div className="rec-compose">
            <h4>{editingIndex >= 0 ? `编辑第 ${editingIndex + 1} 步` : "插入步骤"}</h4>
            <select value={draft.action} onChange={(e) => setDraft({ action: e.target.value })}>
              <option value="" disabled>选择动作…</option>
              {catalog.map((item) => <option key={item.action} value={item.action}>{item.category} · {item.label}</option>)}
            </select>
            <ActionFields step={draft} spec={catalog.find((item) => item.action === draft.action)}
              elements={elements} projectId={projectId} onUploadError={setErr}
              onChange={(patch) => setDraft((previous) => ({ ...previous, ...patch }))} />
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn-sm" onClick={addStep}>{editingIndex >= 0 ? "保存该步骤" : "+ 添加到末尾"}</button>
              {editingIndex >= 0 && (
                <button className="btn-sm" onClick={() => { setEditingIndex(-1); setDraft({ action: "", value: "" }); }}>取消编辑</button>
              )}
            </div>
          </div>

          {err && <ErrorMessage message={err} />}
          {msg && (
            <div style={{ padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                          background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{msg}</div>
          )}
        </div>

        <div className="modal-foot">
          <span className="modal-foot-info">保存后可直接「调试运行」验证，跑通再加入用例集批量执行。</span>
          <button className="btn-sm" onClick={onClose} disabled={busy}>关闭</button>
          {steps.length > 0 && (
            <button className="btn-sm" onClick={clearSteps} disabled={busy}
                    style={{ color: "var(--c-bad-soft)", borderColor: "rgba(var(--c-bad-strong-rgb),0.4)" }}>
              清除步骤
            </button>
          )}
          <button className="btn-sm" disabled={busy}
                  onClick={() => navigate(`/atp/debug?case_id=${encodeURIComponent(caseId)}`)}>调试运行</button>
          {status === "PENDING_CONFIRM" && steps.length > 0 ? (
            <button className="btn-primary" onClick={confirmDraft} disabled={busy}>确认草稿为可执行</button>
          ) : (
            <button className="btn-primary" onClick={() => save()} disabled={busy || !steps.length}>
              {busy ? "保存中…" : "保存执行步骤"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function ActionFields({ step, spec, elements = [], showElement = true, projectId, onUploadError, onChange }) {
  if (!spec) return null;
  const fields = spec.fields || [];
  return (
    <div style={{ display: "grid", gap: 5, width: "100%" }}>
      {showElement && spec.requires_element && (
        <select value={(step.element || {}).stable_key || (step.element || {}).selector || ""} onChange={(event) => {
          const selected = elements.find((item) => (item.stable_key || item.primary_selector) === event.target.value);
          onChange({ element: selected ? { stable_key: selected.stable_key, selector: selected.primary_selector,
            name: selected.name, element_id: selected.id, page_url: selected.page_url,
            unbound: !selected.stable_key } : {} });
        }}>
          <option value="">— 选择元素 —</option>
          {elements.map((item) => <option key={item.id} value={item.stable_key || item.primary_selector}>
            {item.name || item.stable_key}{item.stable_key ? "" : " · 本次触碰"}
          </option>)}
        </select>
      )}
      {fields.map((field) => (
        <input key={field} value={typeof step[field] === "object" ? JSON.stringify(step[field]) : (step[field] ?? "")}
          placeholder={{ value: "值 / 地址 / 按键", expected: "期望文本", request: '请求 JSON，如 {"method":"GET","path":"/api"}',
            capture: '取值 JSON，如 {"token":"$.data.token"}', expect: '断言 JSON，如 {"status":200}',
            query: '查询 JSON，如 {"address":"..."}', sql: "只读 SQL", name: "变量名" }[field] || field}
          onChange={(event) => onChange({ [field]: event.target.value })} style={{ width: "100%" }} />
      ))}
      {spec.category === "文件操作" && step.action !== "download_file" && (
        <label className="muted" style={{ fontSize: 12 }}>
          从本机选择{step.action === "upload_directory_chooser" ? "目录" : "文件"}并暂存到后端
          <input type="file" multiple={step.action === "upload_directory_chooser"}
            {...(step.action === "upload_directory_chooser" ? { webkitdirectory: "" } : {})}
            onChange={async (event) => {
              const files = Array.from(event.target.files || []);
              if (!files.length) return;
              try {
                const directory = step.action === "upload_directory_chooser";
                const result = await uiFlows.uploadAssets(projectId, files, directory);
                onChange({ value: directory ? result.directory : result.paths[0] });
                onUploadError?.("");
              } catch (error) { onUploadError?.(error?.message || "上传文件失败"); }
            }} />
        </label>
      )}
      {!fields.length && <span className="muted">{step.description || "无需参数"}</span>}
    </div>
  );
}
