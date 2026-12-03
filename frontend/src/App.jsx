import React, { useEffect, useState } from "react";
import { Routes, Route, Navigate, useNavigate } from "react-router-dom";
import { AppProvider, useApp } from "./context/AppContext.jsx";
import { fetchServerModels } from "./llmModels.js";
import { api } from "./api.js";
import { getProjectKey } from "./store.js";
import WorkspaceLayout from "./components/WorkspaceLayout.jsx";

function AtpProjectAccessGate({ children }) {
  const { currentProject } = useApp();
  const navigate = useNavigate();
  const [access, setAccess] = useState({ project: "", status: "allowed" });

  useEffect(() => {
    let disposed = false;

    if (!currentProject) {
      setAccess({ project: "", status: "allowed" });
      return () => { disposed = true; };
    }

    setAccess({ project: currentProject, status: "checking" });
    (async () => {
      try {
        const data = await api.listProjects();
        const project = (data.projects || []).find(item => item.name === currentProject);
        if (!project?.has_password) {
          if (!disposed) setAccess({ project: currentProject, status: "allowed" });
          return;
        }

        const key = getProjectKey(currentProject);
        if (!key) {
          if (!disposed) setAccess({ project: currentProject, status: "locked" });
          return;
        }

        await api.unlockProject(currentProject, key);
        if (!disposed) setAccess({ project: currentProject, status: "allowed" });
      } catch {
        if (!disposed) setAccess({ project: currentProject, status: "locked" });
      }
    })();

    return () => { disposed = true; };
  }, [currentProject]);

  if (!currentProject) return children;

  if (access.project !== currentProject || access.status === "checking") {
    return (
      <div className="card" style={{ padding: "36px", textAlign: "center", color: "var(--c-text-3)" }}>
        正在确认项目访问权限…
      </div>
    );
  }

  if (access.status === "locked") {
    return (
      <div className="card" style={{ maxWidth: "620px", margin: "40px auto", padding: "32px", textAlign: "center" }}>
        <span className="mi" style={{ color: "var(--c-warn)", fontSize: "42px", display: "block", marginBottom: "12px" }}>lock</span>
        <h2 style={{ margin: "0 0 8px", fontSize: "18px" }}>项目需要解锁</h2>
        <p style={{ margin: "0 0 20px", color: "var(--c-text-3)", fontSize: "13px", lineHeight: 1.7 }}>
          “{currentProject}”受项目密码保护。请先在项目设置中输入正确密码，再进入自动化测试功能。
        </p>
        <button className="btn-primary" onClick={() => navigate("/projects")}>前往项目设置解锁</button>
      </div>
    );
  }

  return children;
}

function AppRoutes({ views, edition }) {
  const { featureFlags, featureFlagsLoaded } = useApp();
  const {
    Sidebar, ProjectTopBar, LoadingSpinner,
    Projects, Folders, Memory, Chat, Results, CaseGen, Conflicts, Settings,
    TestDashboard, TestWebCases, TestApiCases, TestScenarios, TestExecutions, TestBugs,
    TestReports, TestAssets, TestRegression, TestBaselines, TestChat, TestDebug,
  } = views;
  const atpEnabled = featureFlags.enable_aitestpilot;
  const atpRoute = (page) => {
    if (!featureFlagsLoaded) return <LoadingSpinner message="正在读取工作区配置…" />;
    return atpEnabled ? <AtpProjectAccessGate>{page}</AtpProjectAccessGate> : <Navigate to="/projects" replace />;
  };

  return (
    <WorkspaceLayout edition={edition} Sidebar={Sidebar} ProjectTopBar={ProjectTopBar}>
        <Routes>
          <Route path="/projects" element={<Projects />} />
          <Route path="/folders" element={<Folders />} />
          <Route path="/memory" element={<Memory />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/results" element={<Results />} />
          <Route path="/casegen" element={<CaseGen />} />
          <Route path="/conflicts" element={<Conflicts />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/atp/dashboard" element={atpRoute(<TestDashboard />)} />
          <Route path="/atp/web-cases" element={atpRoute(<TestWebCases />)} />
          <Route path="/atp/api-cases" element={atpRoute(<TestApiCases />)} />
          <Route path="/atp/scenarios" element={atpRoute(<TestScenarios />)} />
          {/* 老链接兜底：需求/接口文档/用例/用例集都改成了新页面 */}
          <Route path="/atp/requirements" element={<Navigate to="/atp/web-cases" replace />} />
          <Route path="/atp/api-specs" element={<Navigate to="/atp/api-cases" replace />} />
          <Route path="/atp/cases" element={<Navigate to="/atp/web-cases" replace />} />
          <Route path="/atp/suites" element={<Navigate to="/atp/scenarios" replace />} />
          <Route path="/atp/elements" element={<Navigate to="/atp/web-cases" replace />} />
          <Route path="/atp/executions" element={atpRoute(<TestExecutions />)} />
          <Route path="/atp/bugs" element={atpRoute(<TestBugs />)} />
          <Route path="/atp/reports" element={atpRoute(<TestReports />)} />
          <Route path="/atp/assets" element={atpRoute(<TestAssets />)} />
          <Route path="/atp/debug" element={atpRoute(<TestDebug />)} />
          <Route path="/atp/regression" element={atpRoute(<TestRegression />)} />
          <Route path="/atp/baselines" element={atpRoute(<TestBaselines />)} />
          <Route path="/atp/chat" element={atpRoute(<TestChat />)} />
          <Route path="*" element={<Navigate to="/projects" replace />} />
        </Routes>
    </WorkspaceLayout>
  );
}

export default function App({ views, edition }) {
  // 启动时拉取设置页保存的模型列表，全平台下拉统一生效（失败静默走内置默认）
  useEffect(() => { fetchServerModels(api).catch(() => {}); }, []);
  return (
    <AppProvider>
      <AppRoutes views={views} edition={edition} />
    </AppProvider>
  );
}
