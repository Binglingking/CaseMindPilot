import React, { createContext, useContext, useState, useCallback, useEffect } from "react";
import { ATP_API_BASE } from "../config.js";

const AppContext = createContext({
  currentProject: "",
  setCurrentProject: () => {},
  featureFlags: {},
  featureFlagsLoaded: false,
  refreshFlags: () => {},
});

export function useApp() {
  return useContext(AppContext);
}

function readProject() {
  try {
    // 优先读取 AppContext 自己的 key，fallback 到 store.js 的 key
    return localStorage.getItem("casemindpilot.project")
        || localStorage.getItem("casemind.project")
        || "";
  } catch { return ""; }
}

export function AppProvider({ children }) {
  const [currentProject, setCurrentProjectState] = useState(() => readProject());
  const [featureFlags, setFeatureFlags] = useState({});
  const [featureFlagsLoaded, setFeatureFlagsLoaded] = useState(false);

  const setCurrentProject = useCallback((name) => {
    localStorage.setItem("casemindpilot.project", name || "");
    localStorage.setItem("casemind.project", name || "");
    setCurrentProjectState(name || "");
    window.dispatchEvent(new Event("casemindpilot:project"));
    window.dispatchEvent(new Event("casemind:project"));
  }, []);

  // 监听 store.js 的 project 变更事件，同步到 AppContext
  useEffect(() => {
    const handler = () => {
      const p = readProject();
      setCurrentProjectState(p);
    };
    window.addEventListener("casemind:project", handler);
    return () => window.removeEventListener("casemind:project", handler);
  }, []);

  const refreshFlags = useCallback(async () => {
    try {
      const res = await fetch(`${ATP_API_BASE}/features`);
      const data = await res.json();
      setFeatureFlags(data);
    } catch {
      // Keep current flags
    } finally {
      setFeatureFlagsLoaded(true);
    }
  }, []);

  useEffect(() => {
    refreshFlags();
  }, [refreshFlags]);

  return (
    <AppContext.Provider value={{ currentProject, setCurrentProject, featureFlags, featureFlagsLoaded, refreshFlags }}>
      {children}
    </AppContext.Provider>
  );
}
