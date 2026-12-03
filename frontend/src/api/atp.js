import { get, post, put, del, upload, fetchDocument } from "./client.js";
import { ATP_API_BASE } from "../config.js";

export const testCases = {
  // 分页信封 {items,total,page,page_size}。kind=web|api 过滤用例类型；
  // ATP 只有这两类用例（需求与文档统一在 CaseMind 侧）。
  list: (projectId, { kind = "", keyword = "", status = "", page = 1, page_size = 100 } = {}) => {
    const qs = new URLSearchParams({
      project_id: projectId, page: String(page), page_size: String(page_size),
    });
    if (kind) qs.set("kind", kind);
    if (keyword) qs.set("keyword", keyword);
    if (status) qs.set("status", status);
    return get(`/cases?${qs}`);
  },
  get: (id) => get(`/cases/${id}`),
  // 新建空用例：kind=web 建 WebUI 用例，kind=api 建 API 用例
  create: (data) => post("/cases", data),
  update: (id, data) => put(`/cases/${id}`, data),
  remove: (id) => del(`/cases/${id}`),
  duplicate: (id, title = "") => post(`/cases/${id}/duplicate`, { title }),
  // 执行步骤是唯一执行源：录制/手编写入 READY，AI 草稿进待确认区
  execSteps: (id) => get(`/cases/${id}/exec-steps`),
  saveExecSteps: (id, steps, source = "MANUAL") =>
    put(`/cases/${id}/exec-steps`, { steps, source }),
  confirmExecSteps: (id) => post(`/cases/${id}/exec-steps/confirm`, {}),
  clearExecSteps: (id) => del(`/cases/${id}/exec-steps`),
  // 一句话 → WebUI 步骤草稿（产物只能是待确认草稿）
  draftSteps: (id, instruction) => post(`/cases/${id}/draft-steps`, { instruction }),
  // 调试运行：单用例 + 可见浏览器，复用既有 run 与 SSE 进度通道
  debugRun: (projectId, caseId, name = "") =>
    post("/runs", { project_id: projectId, case_ids: [caseId], debug: true, name }),
};

// 场景：WebUI 与 API 用例的混合有序串联（执行记录通过 suite_id 归属）
export const scenarios = {
  list: (projectId) => get(`/suites?project_id=${encodeURIComponent(projectId)}`),
  get: (id) => get(`/suites/${id}`),
  create: (data) => post("/suites", data),
  update: (id, data) => put(`/suites/${id}`, data),
  remove: (id) => del(`/suites/${id}`),
  // 整场景执行：按成员顺序串行跑（WebUI 走浏览器、API 走 smoke）
  run: (projectId, scenario, name = "") =>
    post("/runs", {
      project_id: projectId, case_ids: scenario.case_ids || [],
      suite_id: scenario.id, name: name || `场景·${scenario.name}`,
    }),
};

export const testRuns = {
  list: (projectId) => get(`/runs?project_id=${encodeURIComponent(projectId)}`),
  get: (id) => get(`/runs/${id}`),
  create: (data) => post("/runs", data),
  cancel: (id) => post(`/runs/${id}/cancel`),
  results: (id) => get(`/runs/${id}/results`),
  // 修复清单#9：回放数据（视频/trace/DOM 快照）
  replay: (runId, resultId) => get(`/runs/${runId}/results/${resultId}/replay`),
  // SSE 实时进度（调试运行页复用，不新建执行引擎）
  eventsUrl: (id) => `${ATP_API_BASE}/runs/${encodeURIComponent(id)}/events`,
};

export const bugs = {
  list: (projectId) => get(`/bugs?project_id=${encodeURIComponent(projectId)}`),
  get: (id) => get(`/bugs/${id}`),
  update: (id, data) => put(`/bugs/${id}`, data),
  comment: (id, data) => post(`/bugs/${id}/comments`, data),
  verify: (id) => post(`/bugs/${id}/verify`, {}),
};

// M2-1 项目测试环境配置（每个 CaseMind 项目一份，关联键 = 项目名）
export const projectEnv = {
  get: (projectId) => get(`/project-env?project_id=${encodeURIComponent(projectId)}`),
  save: (data) => put("/project-env", data),
};

// M3-1：接口契约（OpenAPI 3 / Swagger 2）导入与端点浏览
export const apiSpecs = {
  list: (projectId) => get(`/api-specs?project_id=${encodeURIComponent(projectId)}`),
  get: (specId) => get(`/api-specs/${specId}`),
  importContent: (data) => post("/api-specs/import-content", data),
  importUrl: (data) => post("/api-specs/import-url", data),
  importFile: (projectId, file, name = "") => {
    const fd = new FormData();
    fd.append("project_id", projectId);
    if (name) fd.append("name", name);
    fd.append("file", file);
    return upload("/api-specs/import-file", fd);
  },
  // 按契约生成 API 用例（LLM 推断请求 → 待确认草稿）
  generateCases: (specId, data) => post(`/api-specs/${specId}/generate-cases`, data),
};

export const reports = {
  list: (projectId) => get(`/reports?project_id=${encodeURIComponent(projectId)}`),
  get: (id) => get(`/reports/${id}`),
  htmlUrl: (id) => `${ATP_API_BASE}/reports/${encodeURIComponent(id)}/html`,
  pdfUrl: (id) => `${ATP_API_BASE}/reports/${encodeURIComponent(id)}/pdf`,
  fetchHtml: (id) => fetchDocument(`/reports/${encodeURIComponent(id)}/html`),
  fetchPdf: (id) => fetchDocument(`/reports/${encodeURIComponent(id)}/pdf`),
  comparison: (leftId, rightId) => get(`/reports/${leftId}/comparison?right_id=${encodeURIComponent(rightId)}`),
  trends: (projectId) => get(`/projects/${encodeURIComponent(projectId)}/report-trends`),
};

export const finalReports = {
  generate: (projectId, version = "", runIds = []) => {
    const query = new URLSearchParams();
    if (version) query.set("version", version);
    if (runIds.length) query.set("run_ids", runIds.join(","));
    const suffix = query.toString() ? `?${query}` : "";
    return get(`/projects/${encodeURIComponent(projectId)}/final-report${suffix}`);
  },
  list: (projectId) => get(`/final-reports?project_id=${encodeURIComponent(projectId)}`),
  get: (id) => get(`/final-reports/${id}`),
  htmlUrl: (id) => `${ATP_API_BASE}/final-reports/${encodeURIComponent(id)}/html`,
  pdfUrl: (id) => `${ATP_API_BASE}/final-reports/${encodeURIComponent(id)}/pdf`,
  fetchHtml: (id) => fetchDocument(`/final-reports/${encodeURIComponent(id)}/html`),
  fetchPdf: (id) => fetchDocument(`/final-reports/${encodeURIComponent(id)}/pdf`),
  signOff: (id, data) => post(`/final-reports/${id}/sign-off`, data),
};

export const assets = {
  list: (projectId) => get(`/assets?project_id=${encodeURIComponent(projectId)}`),
  promote: (data) => post("/assets/promote", data),
};

export const regression = {
  recommend: (data) => post("/regression/recommend", data),
  execute: (data) => post("/regression/execute", data),
};

export const visualBaselines = {
  list: (caseId) => caseId ? get(`/baselines?case_id=${encodeURIComponent(caseId)}`) : get("/baselines"),
  create: (data) => post("/baselines", data),
  approve: (id) => post(`/baselines/${id}/approve`),
  // 修复清单#9：截图上传（multipart）
  upload: (caseId, stepNo, file, description = "") => {
    const fd = new FormData();
    fd.append("case_id", caseId);
    fd.append("step_no", String(stepNo || 1));
    fd.append("semantic_description", description);
    fd.append("file", file);
    return upload("/baselines/upload", fd);
  },
  imageUrl: (id) => `${ATP_API_BASE}/baselines/${id}/image`,
};

export const chat = {
  send: (data) => post("/chat", data),
  history: (projectId) => get(`/chat/history?project_id=${encodeURIComponent(projectId)}`),
};

export const settings = {
  // 当前生效的 LLM 配置（不含 API Key 明文），供 AI 页面「当前模型」徽标显示
  getLlm: () => get("/settings/llm"),
};

export const projects = {
  list: () => get("/projects"),
  create: (data) => post("/projects", data),
  update: (id, data) => put(`/projects/${id}`, data),
};

export const features = {
  get: () => get("/features"),
};

// M5-1 页面探索 + 元素库：录制/可视化编排/自愈共用的「接地」元素来源
export const uiLibrary = {
  // 触发页面探索并把元素写入元素库（返回 pages_created / elements_created / error）
  explore: (projectId, baseUrl = "") =>
    post("/ui-library/explore", { project_id: projectId, base_url: baseUrl }),
  pages: (projectId) => get(`/ui-library/pages?project_id=${encodeURIComponent(projectId)}`),
  elements: (projectId, { pageId = "", keyword = "", status = "" } = {}) => {
    const qs = new URLSearchParams({ project_id: projectId });
    if (pageId) qs.set("page_id", pageId);
    if (keyword) qs.set("keyword", keyword);
    if (status) qs.set("status", status);
    return get(`/ui-library/elements?${qs}`);
  },
  createElement: (data) => post("/ui-library/elements", data),
  updateElement: (id, data) => put(`/ui-library/elements/${id}`, data),
  retireElement: (id) => del(`/ui-library/elements/${id}`),
};

// 录制会话：产物直接写入绑定用例的执行步骤（不再有独立的「流程」实体）
export const uiFlows = {
  uploadAssets: (projectId, files, directory = false) => {
    const formData = new FormData();
    formData.append("project_id", projectId);
    formData.append("directory", String(directory));
    for (const file of files) formData.append("files", file);
    return upload("/ui-flows/uploads", formData);
  },
  // 41 项动作目录（侧栏插入断言/API/DB/文件/验证码等复杂步骤用）
  actions: () => get("/ui-flows/actions"),
  connectors: (projectId) => get(`/ui-flows/connectors?project_id=${encodeURIComponent(projectId)}`),
  testConnector: (projectId, action) => post("/ui-flows/connectors/test", { project_id: projectId, action }),
  startSession: (data) => post("/ui-flows/record-sessions", data),
  session: (id, projectId) => get(`/ui-flows/record-sessions/${encodeURIComponent(id)}?project_id=${encodeURIComponent(projectId)}`),
  pauseSession: (id, projectId) => post(`/ui-flows/record-sessions/${encodeURIComponent(id)}/pause`, { project_id: projectId }),
  appendStep: (id, projectId, step) => post(`/ui-flows/record-sessions/${encodeURIComponent(id)}/steps`, { project_id: projectId, step }),
  editSteps: (id, projectId, steps) => put(`/ui-flows/record-sessions/${encodeURIComponent(id)}/steps`, { project_id: projectId, steps }),
  stopSession: (id, projectId) => post(`/ui-flows/record-sessions/${encodeURIComponent(id)}/stop`, { project_id: projectId }),
  deleteSession: (id, projectId) => del(`/ui-flows/record-sessions/${encodeURIComponent(id)}?project_id=${encodeURIComponent(projectId)}`),
  // 回退通道：粘贴 Playwright codegen 产物 → 写入用例执行步骤
  importCode: (data) => post("/ui-flows/record-import", data),
};

export const imports = {
  sources: (projectId, sourceType, target) => {
    const params = new URLSearchParams({ project_id: projectId });
    if (sourceType) params.set("source_type", sourceType);
    if (target) params.set("target", target);
    return get(`/import/sources?${params}`);
  },
  importRequirement: (data) => post("/import/requirement", data),
  importCases: (data) => post("/import/cases", data),
};

export const risk = {
  score: (projectId) => post("/risk/score", { project_id: projectId }),
  scores: (projectId, params = {}) => {
    const qs = new URLSearchParams({ project_id: projectId, ...params }).toString();
    return get(`/risk/scores?${qs}`);
  },
  caseDetail: (caseId, projectId) => get(`/risk/scores/${encodeURIComponent(caseId)}?project_id=${encodeURIComponent(projectId)}`),
  dashboard: (projectId) => get(`/risk/dashboard?project_id=${encodeURIComponent(projectId)}`),
  strategy: (riskScore) => get(`/risk/strategy?risk_score=${riskScore}`),
  decisions: (data) => post("/risk/decisions", data),
};
