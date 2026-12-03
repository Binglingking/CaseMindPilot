import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import * as atp from "../../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import { AUTO_LABELS } from "./TestWebCases.jsx";

const inputStyle = {
  width: "100%", background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)",
  color: "var(--c-text)", padding: "10px 14px", borderRadius: "10px", fontSize: "13px", outline: "none",
};

const TYPE_LABEL = { WEB: "WebUI", API: "API" };

/**
 * 场景页：WebUI 与 API 用例的**混合有序串联**，是批量执行的主单位。
 * 数据层沿用 test_suites 表与 test_runs.suite_id（仅前端语义改称「场景」）。
 */
export default function TestScenarios() {
  const { currentProject } = useApp();
  const [scenarios, setScenarios] = useState([]);
  const [cases, setCases] = useState([]);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [openId, setOpenId] = useState("");
  const [form, setForm] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(null);
  const [keyword, setKeyword] = useState("");

  const caseMap = useMemo(() => {
    const map = {};
    cases.forEach((c) => { map[c.id] = c; });
    return map;
  }, [cases]);

  const load = useCallback(async () => {
    if (!currentProject) return;
    setLoading(true);
    setError("");
    try {
      const [scenarioRes, caseRes, runRes] = await Promise.all([
        atp.scenarios.list(currentProject),
        atp.testCases.list(currentProject, { page_size: 500 }),
        atp.testRuns.list(currentProject),
      ]);
      setScenarios(scenarioRes.items || []);
      setCases(caseRes.items || []);
      setRuns(runRes || []);
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  }, [currentProject]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { setOpenId(""); setForm(null); }, [currentProject]);

  // 每个场景最近一次执行记录（按 suite_id 归属）
  const lastRunOf = useCallback((suiteId) => {
    const matched = runs.filter((r) => r.suite_id === suiteId);
    if (!matched.length) return null;
    return matched.reduce((acc, r) => ((r.created_at || "") > (acc.created_at || "") ? r : acc), matched[0]);
  }, [runs]);

  const save = async () => {
    if (!form?.name.trim()) { setNotice("请填写场景名称"); return; }
    setBusy(true); setNotice("");
    try {
      if (form.id) {
        await atp.scenarios.update(form.id, {
          name: form.name.trim(), description: form.description, case_ids: form.case_ids,
        });
        setNotice("已保存场景。");
      } else {
        await atp.scenarios.create({
          project_id: currentProject, name: form.name.trim(),
          description: form.description, case_ids: form.case_ids,
        });
        setNotice("已创建场景。");
      }
      setForm(null);
      await load();
    } catch (e) { setNotice(`保存失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  const runScenario = async (scenario) => {
    if (!scenario.case_ids?.length) { setNotice("该场景还没有成员"); return; }
    setBusy(true); setNotice("");
    try {
      const run = await atp.scenarios.run(currentProject, scenario);
      setNotice(`已启动场景执行（run ${run.id.slice(0, 8)}）；WebUI 走浏览器、API 走 smoke，按顺序串行。`);
      await load();
    } catch (e) { setNotice(`启动失败：${e.message || e}`); }
    finally { setBusy(false); }
  };

  const toggleCase = (caseId) => {
    setForm((prev) => {
      if (!prev) return prev;
      const has = prev.case_ids.includes(caseId);
      return { ...prev, case_ids: has ? prev.case_ids.filter((x) => x !== caseId) : [...prev.case_ids, caseId] };
    });
  };

  const move = (caseId, delta) => {
    setForm((prev) => {
      if (!prev) return prev;
      const ids = [...prev.case_ids];
      const index = ids.indexOf(caseId);
      const next = index + delta;
      if (index < 0 || next < 0 || next >= ids.length) return prev;
      [ids[index], ids[next]] = [ids[next], ids[index]];
      return { ...prev, case_ids: ids };
    });
  };

  const candidates = useMemo(() => {
    const needle = keyword.trim().toLowerCase();
    return needle ? cases.filter((c) => (c.title || "").toLowerCase().includes(needle)) : cases;
  }, [cases, keyword]);

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="playlist_play" />;
  if (loading && !scenarios.length) return <LoadingSpinner />;


  return (
    <>
      <PageHeader
        title="场景"
        subtitle="WebUI 与 API 用例的有序串联，是批量执行的主单位；执行记录按场景归属。"
        actions={
          <button className="btn-primary" disabled={busy}
                  onClick={() => setForm({ id: "", name: "", description: "", case_ids: [] })}>
            <span className="mi" style={{ fontSize: 16, verticalAlign: "-3px", marginRight: 4 }}>add</span>
            新建场景
          </button>
        }
      />
      {error && <ErrorMessage message={error} onRetry={load} />}
      {notice && (
        <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "10px", fontSize: "13px",
                      background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{notice}</div>
      )}

      {form && (
        <div className="card" style={{ marginBottom: "16px" }}>
          <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "12px" }}>
            {form.id ? "编辑场景" : "新建场景"}
          </h3>
          <input style={{ ...inputStyle, marginBottom: "10px" }} placeholder="场景名称，如「登录 + 下单主流程」"
                 value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input style={{ ...inputStyle, marginBottom: "14px" }} placeholder="描述（可选）"
                 value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />

          <div style={{ display: "flex", gap: "10px", alignItems: "center", marginBottom: "8px" }}>
            <span style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
              选择成员（勾选顺序即执行顺序，WebUI 与 API 可混排，已选 {form.case_ids.length} 条）
            </span>
            <input style={{ ...inputStyle, maxWidth: "220px", marginLeft: "auto" }} placeholder="搜索用例…"
                   value={keyword} onChange={(e) => setKeyword(e.target.value)} />
          </div>
          <div style={{ maxHeight: "320px", overflowY: "auto", border: "1px solid var(--c-border-soft)", borderRadius: "10px" }}>
            {candidates.length === 0 && (
              <div style={{ padding: "14px", color: "var(--c-text-4)", fontSize: "13px" }}>
                没有可选用例——先到「WebUI 用例」录制或在「API 用例」新建。
              </div>
            )}
            {candidates.map((c) => {
              const checked = form.case_ids.includes(c.id);
              const order = form.case_ids.indexOf(c.id) + 1;
              return (
                <div key={c.id} style={{ display: "flex", alignItems: "center", gap: "10px", padding: "8px 12px",
                                          borderBottom: "1px solid var(--c-border-soft)" }}>
                  <label style={{ display: "flex", alignItems: "center", gap: "8px", flex: 1, cursor: "pointer" }}>
                    <input type="checkbox" checked={checked} onChange={() => toggleCase(c.id)} />
                    <span style={{ fontSize: "11px", padding: "1px 6px", borderRadius: "6px",
                                   background: "rgba(var(--c-primary-rgb),0.12)", color: "var(--c-primary)" }}>
                      {TYPE_LABEL[c.case_type] || c.case_type}
                    </span>
                    <span style={{ fontSize: "13px" }}>{c.title}</span>
                    <StatusBadge status={c.automation_status} labels={AUTO_LABELS} />
                  </label>
                  {checked && (
                    <span style={{ display: "flex", alignItems: "center", gap: "4px" }}>
                      <span style={{ fontSize: "11px", color: "var(--c-primary)", fontFamily: "monospace" }}>#{order}</span>
                      <button className="btn-sm" style={{ padding: "1px 6px" }} onClick={() => move(c.id, -1)}>↑</button>
                      <button className="btn-sm" style={{ padding: "1px 6px" }} onClick={() => move(c.id, 1)}>↓</button>
                    </span>
                  )}
                </div>
              );
            })}
          </div>
          <div style={{ display: "flex", gap: "10px", marginTop: "14px" }}>
            <button className="btn-primary" disabled={busy} onClick={save}>保存</button>
            <button className="btn-sm" onClick={() => setForm(null)}>取消</button>
          </div>
        </div>
      )}

      {scenarios.length === 0 && !form ? (
        <EmptyState message="还没有场景——把要串起来跑的几个用例组一个" icon="playlist_play"
                    action="新建场景" onAction={() => setForm({ id: "", name: "", description: "", case_ids: [] })} />
      ) : (
        scenarios.map((scenario) => {
          const members = scenario.case_ids || [];
          const executable = members.filter((id) => (caseMap[id]?.automation_status || "") !== "MANUAL_ONLY").length;
          const lastRun = lastRunOf(scenario.id);
          return (
            <div key={scenario.id} className="card" style={{ marginBottom: "12px" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
                <span style={{ fontSize: "15px", fontWeight: 600 }}>{scenario.name}</span>
                <span style={{ fontSize: "12px", color: "var(--c-text-4)" }}>
                  共 {scenario.case_count} 条 · 可执行 {executable} 条
                </span>
                {lastRun && (
                  <span style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px" }}>
                    <span style={{ color: "var(--c-text-4)" }}>最近：</span>
                    <StatusBadge status={lastRun.status} />
                    <span style={{ color: "var(--c-text-4)", fontFamily: "monospace" }}>
                      {(lastRun.created_at || "").slice(0, 19)}
                    </span>
                  </span>
                )}
                {scenario.tags?.map((tag) => (
                  <span key={tag} style={{ fontSize: "11px", padding: "1px 8px", borderRadius: "8px",
                                           background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)" }}>{tag}</span>
                ))}
                <span style={{ marginLeft: "auto", display: "flex", gap: "8px" }}>
                  <button className="btn-primary" style={{ fontSize: "12px" }} disabled={busy}
                          onClick={() => runScenario(scenario)}>执行场景</button>
                  <button className="btn-sm" onClick={() => setOpenId(openId === scenario.id ? "" : scenario.id)}>
                    {openId === scenario.id ? "收起" : "查看成员"}
                  </button>
                  <button className="btn-sm"
                          onClick={() => setForm({ id: scenario.id, name: scenario.name,
                            description: scenario.description || "", case_ids: [...members] })}>编辑</button>
                  <button className="btn-sm" style={{ color: "var(--c-bad-soft)", borderColor: "rgba(var(--c-bad-strong-rgb),0.4)" }}
                          onClick={() => setConfirmDelete(scenario)}>删除</button>
                </span>
              </div>
              {scenario.description && (
                <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginTop: "6px" }}>{scenario.description}</div>
              )}
              {openId === scenario.id && (
                <ol style={{ margin: "10px 0 0", paddingLeft: "20px" }}>
                  {members.map((id) => {
                    const c = caseMap[id];
                    return (
                      <li key={id} style={{ fontSize: "13px", color: "var(--c-text-2)", padding: "3px 0" }}>
                        {c ? (
                          <>
                            <span style={{ fontSize: "11px", marginRight: "6px", padding: "1px 6px",
                                           borderRadius: "6px", background: "rgba(var(--c-primary-rgb),0.12)",
                                           color: "var(--c-primary)" }}>
                              {TYPE_LABEL[c.case_type] || c.case_type}
                            </span>
                            {c.title}
                            <span style={{ marginLeft: "8px" }}><StatusBadge status={c.automation_status} labels={AUTO_LABELS} /></span>
                          </>
                        ) : `（用例已删除：${id.slice(0, 8)}）`}
                      </li>
                    );
                  })}
                </ol>
              )}
            </div>
          );
        })
      )}

      <ConfirmDialog
        open={!!confirmDelete}
        title="删除场景"
        message={`确定删除「${confirmDelete?.name || ""}」？只删场景本身，用例与历史执行记录都会保留。`}
        onCancel={() => setConfirmDelete(null)}
        onConfirm={async () => {
          const target = confirmDelete;
          setConfirmDelete(null);
          try {
            await atp.scenarios.remove(target.id);
            setNotice("已删除场景。");
            await load();
          } catch (e) { setNotice(`删除失败：${e.message || e}`); }
        }}
      />
    </>
  );
}
