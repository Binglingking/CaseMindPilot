import React, { useEffect, useState } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import * as atp from "../../../api/atp.js";
import PageHeader from "../../components/PageHeader.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";

function asList(value) {
  if (Array.isArray(value)) return value;
  return Array.isArray(value?.items) ? value.items : [];
}

function riskColor(score) {
  if (score >= 80) return { bg: "rgba(220,38,38,0.15)", text: "var(--c-bad-soft)", label: "高风险" };
  if (score >= 50) return { bg: "rgba(234,179,8,0.15)", text: "#fde68a", label: "中风险" };
  if (score > 0) return { bg: "rgba(22,163,74,0.1)", text: "var(--c-ok)", label: "低风险" };
  return { bg: "transparent", text: "var(--c-text-4)", label: "未评分" };
}

export default function TestDashboard() {
  const { currentProject } = useApp();
  const [stats, setStats] = useState(null);
  const [recentRuns, setRecentRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [riskEnabled, setRiskEnabled] = useState(false);
  const [riskDashboard, setRiskDashboard] = useState(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    if (!currentProject) { setLoading(false); return; }
    setLoading(true);
    setError(null);
    Promise.all([
      atp.testRuns.list(currentProject),
      atp.testCases.list(currentProject, { page_size: 500 }),
      atp.bugs.list(currentProject),
      atp.scenarios.list(currentProject),
      atp.features.get().catch(() => ({})),
    ])
      .then(([runData, caseData, bugData, requirementData, features]) => {
        const runs = asList(runData);
        const cases = asList(caseData);
        const bugs = asList(bugData);
        const reqs = asList(requirementData);
        const totalRuns = runs.length;
        const passed = runs.filter(r => r.status === "PASSED").length;
        const failed = runs.filter(r => r.status === "FAILED").length;
        const running = runs.filter(r => r.status === "RUNNING" || r.status === "QUEUED").length;
        setStats({
          scenarios: reqs.items?.length || 0,
          testCases: cases.length,
          webCases: cases.filter((c) => (c.case_type || "").toUpperCase() === "WEB").length,
          apiCases: cases.filter((c) => (c.case_type || "").toUpperCase() === "API").length,
          runsToday: totalRuns,
          passRate: totalRuns > 0 ? Math.round(passed / totalRuns * 100) : 0,
          bugs: bugs.length,
          failed,
          running,
        });
        setRecentRuns(runs.slice(-5).reverse());

        const riskOn = !!(features && features.enable_aitestpilot && features.enable_atp_risk_driven);
        setRiskEnabled(riskOn);

        if (riskOn) {
          return atp.risk.dashboard(currentProject).then(data => {
            setRiskDashboard(data.dashboard || null);
          }).catch(() => setRiskDashboard(null));
        }
      })
      .then(() => setLoading(false))
      .catch(err => { setError(err.message); setLoading(false); });
  }, [currentProject, reloadToken]);

  if (!currentProject) return <EmptyState message="请先选择一个项目查看工作台" icon="dashboard" />;
  if (loading) return <LoadingSpinner />;
  if (error) return <ErrorMessage message={error} onRetry={() => setReloadToken(value => value + 1)} />;

  const statCards = [
    { label: "WebUI 用例", value: stats.webCases, icon: "videocam", color: "var(--c-primary)" },
    { label: "API 用例", value: stats.apiCases, icon: "api", color: "var(--c-info)" },
    { label: "场景数", value: stats.scenarios, icon: "playlist_play", color: "var(--c-warn)" },
    { label: "用例数", value: stats.testCases, icon: "list_alt", color: "var(--c-ok)" },
    { label: "执行次数", value: stats.runsToday, icon: "play_arrow", color: "var(--c-warn)" },
    { label: "通过率", value: `${stats.passRate}%`, icon: "check_circle", color: stats.passRate >= 80 ? "var(--c-ok)" : "var(--c-warn)" },
    { label: "进行中", value: stats.running, icon: "hourglass_top", color: "var(--c-warn)" },
    { label: "Bug 数", value: stats.bugs, icon: "bug_report", color: "var(--c-bad-soft)" },
  ];

  return (
    <>
      <PageHeader title="工作台" subtitle={`项目: ${currentProject}`} />
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "14px", marginBottom: "24px" }}>
        {statCards.map((s, i) => (
          <div className="card" key={i} style={{ textAlign: "center", padding: "20px" }}>
            <span className="mi" style={{ fontSize: "28px", color: s.color, display: "block", marginBottom: "6px" }}>{s.icon}</span>
            <div style={{ fontSize: "26px", fontWeight: 700, fontFamily: "'Space Grotesk', monospace", color: "var(--c-text)" }}>{s.value}</div>
            <div style={{ fontSize: "12px", color: "var(--c-text-3)", marginTop: "4px" }}>{s.label}</div>
          </div>
        ))}
      </div>

      {riskEnabled && riskDashboard && (
        <>
          <div className="card" style={{ marginBottom: "16px" }}>
            <h3 style={{ fontSize: "15px", fontWeight: 700, marginBottom: "16px" }}>
              <span className="mi" style={{ verticalAlign: "-3px", marginRight: "6px", color: "#fde68a" }}>shield</span>
              风险概览
            </h3>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: "10px", marginBottom: "16px" }}>
              <div className="card" style={{ textAlign: "center", padding: "14px", background: "rgba(220,38,38,0.08)" }}>
                <div style={{ fontSize: "22px", fontWeight: 700, color: "var(--c-bad-soft)", fontFamily: "'Space Grotesk', monospace" }}>
                  {riskDashboard.summary?.high_risk || 0}
                </div>
                <div style={{ fontSize: "11px", color: "var(--c-bad-soft)", marginTop: "2px" }}>高风险</div>
              </div>
              <div className="card" style={{ textAlign: "center", padding: "14px", background: "rgba(234,179,8,0.08)" }}>
                <div style={{ fontSize: "22px", fontWeight: 700, color: "#fde68a", fontFamily: "'Space Grotesk', monospace" }}>
                  {riskDashboard.summary?.medium_risk || 0}
                </div>
                <div style={{ fontSize: "11px", color: "#fde68a", marginTop: "2px" }}>中风险</div>
              </div>
              <div className="card" style={{ textAlign: "center", padding: "14px", background: "rgba(22,163,74,0.08)" }}>
                <div style={{ fontSize: "22px", fontWeight: 700, color: "var(--c-ok)", fontFamily: "'Space Grotesk', monospace" }}>
                  {riskDashboard.summary?.low_risk || 0}
                </div>
                <div style={{ fontSize: "11px", color: "var(--c-ok)", marginTop: "2px" }}>低风险</div>
              </div>
              <div className="card" style={{ textAlign: "center", padding: "14px" }}>
                <div style={{ fontSize: "22px", fontWeight: 700, color: "var(--c-text)", fontFamily: "'Space Grotesk', monospace" }}>
                  {riskDashboard.summary?.average_score || 0}
                </div>
                <div style={{ fontSize: "11px", color: "var(--c-text-3)", marginTop: "2px" }}>平均风险评分</div>
              </div>
            </div>

            {riskDashboard.top_risk_cases && riskDashboard.top_risk_cases.length > 0 && (
              <div>
                <h4 style={{ fontSize: "13px", fontWeight: 600, marginBottom: "8px", color: "var(--c-primary)" }}>Top 高风险用例</h4>
                {riskDashboard.top_risk_cases.slice(0, 5).map((tc, i) => {
                  const c = riskColor(tc.risk_score);
                  return (
                    <div key={i} style={{
                      display: "flex", alignItems: "center", gap: "10px",
                      padding: "8px 0", borderBottom: i < 4 ? "1px solid rgba(var(--c-card2-rgb),0.5)" : "none",
                    }}>
                      <span style={{
                        padding: "2px 8px", borderRadius: "8px", fontSize: "11px", fontWeight: 600,
                        background: c.bg, color: c.text, fontFamily: "'Space Grotesk', monospace",
                        minWidth: "32px", textAlign: "center",
                      }}>{tc.risk_score}</span>
                      <span style={{ fontSize: "13px", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {tc.case_title}
                      </span>
                      <span style={{ fontSize: "11px", color: "var(--c-text-4)", background: "rgba(43,41,47,0.4)", padding: "1px 8px", borderRadius: "6px" }}>
                        {tc.module}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            {riskDashboard.top_risk_modules && riskDashboard.top_risk_modules.length > 0 && (
              <div style={{ marginTop: "14px" }}>
                <h4 style={{ fontSize: "13px", fontWeight: 600, marginBottom: "8px", color: "var(--c-primary)" }}>高风险模块</h4>
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  {riskDashboard.top_risk_modules.slice(0, 6).map((mod, i) => (
                    <span key={i} style={{
                      padding: "3px 10px", borderRadius: "8px", fontSize: "11px",
                      background: "rgba(var(--c-primary-rgb),0.08)", color: "var(--c-primary)",
                      border: "1px solid rgba(var(--c-primary-rgb),0.15)",
                    }}>
                      {mod.module} ({mod.avg_score})
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </>
      )}

      <div className="card">
        <h3 style={{ fontSize: "15px", fontWeight: 700, marginBottom: "16px" }}>
          <span className="mi" style={{ verticalAlign: "-3px", marginRight: "6px", color: "var(--c-primary)" }}>history</span>
          最近执行
        </h3>
        {recentRuns.length === 0 ? (
          <EmptyState message="暂无执行记录" icon="play_arrow" />
        ) : (
          recentRuns.map(run => (
            <div key={run.id} className="folder-row" style={{ gridTemplateColumns: "1fr 120px 100px 140px" }}>
              <span style={{ fontSize: "13px" }}>{run.name}</span>
              <StatusBadge status={run.status} />
              <span style={{ fontSize: "12px", color: "var(--c-text-3)", fontFamily: "'Space Grotesk', monospace" }}>
                {run.progress?.current || 0}/{run.progress?.total || 0}
              </span>
              <span style={{ fontSize: "11px", color: "var(--c-text-4)", fontFamily: "'Space Grotesk', monospace" }}>
                {run.created_at ? new Date(run.created_at).toLocaleString() : "-"}
              </span>
            </div>
          ))
        )}
      </div>
    </>
  );
}
