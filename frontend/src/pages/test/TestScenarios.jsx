import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useApp } from "../../context/AppContext.jsx";
import * as atp from "../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import { useLocation } from 'react-router-dom';
import { CirclePlay, Pencil, Workflow } from 'lucide-react';
import { Panel, PanelHeading, RowTitle, SearchField } from '../../components/Workspace.jsx';
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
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
  const { state: intent } = useLocation();
  const [scenarios, setScenarios] = useState([]);
  const [cases, setCases] = useState([]);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [openId, setOpenId] = useState("");
  const [form, setForm] = useState(() => intent?.create === 'scenario' ? { id: '', name: '', description: '', case_ids: [] } : null);
  const [scenarioQuery, setScenarioQuery] = useState('');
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

  if (!currentProject) return <><PageHeader title="场景" /><Panel><EmptyState message="请先选择一个项目" icon="playlist_play" /></Panel></>;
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

      <div className="ui-grid scenario-workspace">
        <Panel className="ui-selection-panel">
          <PanelHeading title="场景列表" />
          <SearchField placeholder="搜索场景…" value={scenarioQuery} onChange={setScenarioQuery} />
          <div className="ui-selection-list">
            {scenarios.filter(item => item.name.toLowerCase().includes(scenarioQuery.trim().toLowerCase())).map(item => {
              const active = (scenarios.find(candidate => candidate.id === openId) || scenarios[0])?.id === item.id;
              const latest = lastRunOf(item.id);
              return <button key={item.id} className="ui-selection-item" type="button" aria-pressed={active} onClick={() => setOpenId(item.id)}><RowTitle title={item.name} description={`${item.case_count ?? item.case_ids?.length ?? 0} 条用例${latest?.created_at ? ` · ${new Date(latest.created_at).toLocaleDateString()}` : ''}`} icon={Workflow} tone="violet" /></button>;
            })}
            {!scenarios.length && <EmptyState message="还没有场景" icon="playlist_play" />}
            {!!scenarios.length && !scenarios.some(item => item.name.toLowerCase().includes(scenarioQuery.trim().toLowerCase())) && <p className="ui-note">没有匹配的场景</p>}
          </div>
        </Panel>
        {(() => {
          const scenario = scenarios.find(item => item.id === openId) || scenarios[0];
          if (!scenario) return <Panel><EmptyState message="将 WebUI 与 API 用例加入一个场景，按顺序执行。" action="新建场景" onAction={() => setForm({ id: '', name: '', description: '', case_ids: [] })} icon="playlist_play" /></Panel>;
          const members = scenario.case_ids || [];
          const run = lastRunOf(scenario.id);
          return <Panel className="scenario-detail">
            <PanelHeading title={scenario.name} description={scenario.description} actions={<div className="ui-actions">
              <button className="ui-button" onClick={() => setForm({ id: scenario.id, name: scenario.name, description: scenario.description || '', case_ids: [...members] })}><Pencil size={16} aria-hidden="true" />编辑场景</button>
              <button className="ui-button ui-button-ink" disabled={busy} onClick={() => runScenario(scenario)}><CirclePlay size={16} aria-hidden="true" />执行场景</button>
            </div>} />
            {!!scenario.tags?.length && <div className="ui-actions">{scenario.tags.map(tag => <span className="ui-pill" key={tag}>{tag}</span>)}</div>}
            <hr className="ui-divider" />
            <PanelHeading title="用例顺序" actions={<span className="ui-note">共 {members.length} 条 · 按列表顺序运行</span>} />
            {members.length ? <ol className="ui-step-list scenario-steps">{members.map((id, index) => {
              const item = caseMap[id];
              return <li key={`${id}-${index}`}><span className="ui-step-number">{index + 1}</span><span><strong>{item?.title || '用例已删除'}</strong><small>{item ? TYPE_LABEL[item.case_type] || item.case_type : id.slice(0, 8)}</small></span>{item && <StatusBadge status={item.automation_status} labels={AUTO_LABELS} />}</li>;
            })}</ol> : <p className="ui-note">尚未添加用例。</p>}
            <hr className="ui-divider" /><PanelHeading title="最近一次执行" description={run?.created_at ? new Date(run.created_at).toLocaleString() : '暂无执行记录'} actions={run && <StatusBadge status={run.status} />} />
            <button className="danger-ghost" onClick={() => setConfirmDelete(scenario)}>删除场景</button>
          </Panel>;
        })()}
      </div>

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
