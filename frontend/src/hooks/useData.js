import { useApi } from "./useApi.js";
import { useCallback, useEffect } from "react";
import * as api from "../api/atp.js";
import { getLLM } from "../store.js";

/** 用例列表（ATP 只有 WebUI / API 两类，按 kind 过滤在调用点传参）。 */
export function useTestCases(projectId) {
  // GET /cases 返回分页信封，这里拉大页解包成数组给下拉/列表消费方
  const { data, loading, error, execute } = useApi(
    (pid) => api.testCases.list(pid, { page_size: 200 }));

  useEffect(() => {
    if (projectId) execute(projectId);
  }, [projectId]);

  return {
    cases: data?.items || [],
    loading: loading || (projectId && !data),
    error,
    refresh: () => projectId && execute(projectId),
    update: async (id, data) => {
      await api.testCases.update(id, data);
      execute(projectId);
    },
  };
}

export function useTestRuns(projectId) {
  const { data, loading, error, execute } = useApi(api.testRuns.list);

  useEffect(() => {
    if (projectId) execute(projectId);
  }, [projectId]);

  return {
    runs: data || [],
    loading: loading || (projectId && !data),
    error,
    refresh: () => projectId && execute(projectId),
    create: async (data) => {
      const result = await api.testRuns.create(data);
      execute(projectId);
      return result;
    },
    cancel: async (id) => {
      await api.testRuns.cancel(id);
      execute(projectId);
    },
    results: async (id) => api.testRuns.results(id),
  };
}

export function useBugs(projectId) {
  const { data, loading, error, execute } = useApi(api.bugs.list);

  useEffect(() => {
    if (projectId) execute(projectId);
  }, [projectId]);

  return {
    bugs: data || [],
    loading: loading || (projectId && !data),
    error,
    refresh: () => projectId && execute(projectId),
  };
}

export function useReports(projectId) {
  const { data, loading, error, execute } = useApi(api.reports.list);

  useEffect(() => {
    if (projectId) execute(projectId);
  }, [projectId]);

  return {
    reports: data || [],
    loading: loading || (projectId && !data),
    error,
    refresh: () => projectId && execute(projectId),
    get: async (id) => {
      try {
        return await api.reports.get(id);
      } catch (err) {
        throw err;
      }
    },
    };
}

export function useAssets(projectId) {
  const { data, loading, error, execute } = useApi(api.assets.list);

  useEffect(() => {
    if (projectId) execute(projectId);
  }, [projectId]);

  return {
    assets: data || [],
    loading: loading || (projectId && !data),
    error,
    refresh: () => projectId && execute(projectId),
    promote: async (data) => {
      await api.assets.promote(data);
      execute(projectId);
    },
  };
}

export function useRegression() {
  const { data, loading, error, execute } = useApi(api.regression.recommend);
  return {
    recommendations: data?.recommendations || [],
    loading,
    error,
    recommend: execute,
  };
}

export function useVisualBaselines(caseId) {
  const { data, loading, error, execute } = useApi(api.visualBaselines.list);

  useEffect(() => {
    execute(caseId);
  }, [caseId]);

  return {
    baselines: data || [],
    loading,
    error,
    refresh: () => execute(caseId),
    create: async (data) => {
      await api.visualBaselines.create(data);
      execute(caseId);
    },
    approve: async (id) => {
      await api.visualBaselines.approve(id);
      execute(caseId);
    },
  };
}

export function useChat(projectId, modelOverride = "") {
  const { data, loading, error, execute } = useApi(api.chat.send);
  const send = useCallback(async (message, confirmToken) => {
    const llm = getLLM();
    return execute({
      project_id: projectId,
      message,
      confirm_token: confirmToken,
      llm: {
        api_key: llm.api_key,
        base_url: llm.base_url,
        model: modelOverride || llm.model,
      },
    });
  }, [projectId, execute, modelOverride]);

  const historyFetcher = useApi(api.chat.history);
  const history = useCallback(() => {
    if (projectId) historyFetcher.execute(projectId);
  }, [projectId, historyFetcher]);

  return {
    send,
    loading,
    error,
    history: historyFetcher.data || [],
    refreshHistory: history,
  };
}
