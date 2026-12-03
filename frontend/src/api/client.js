import { ATP_API_BASE } from "../config.js";
import { getProject, getProjectKey } from "../store.js";

const BASE = ATP_API_BASE;

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

/**
 * M1-6：ATP 请求统一带当前项目身份与密码头。
 *
 * 此前 ATP 客户端从不发 `X-CaseMind-Project`，而后端密码守卫只在带头时生效
 * → 受保护项目的数据（用例/文档/导入源）可被 ATP 端点绕过密码读取。
 * 与 CaseMind 客户端（api.js）保持同一约定：项目名/密钥都 encodeURIComponent。
 * 项目身份缺失（未选项目）时不带头——后端据此放行无项目上下文的请求。
 */
function projectHeaders() {
  const headers = {};
  try {
    const project = getProject();
    if (!project) return headers;
    headers["X-CaseMind-Project"] = encodeURIComponent(project);
    const key = getProjectKey(project);
    if (key) headers["X-CaseMind-Key"] = encodeURIComponent(key);
  } catch { /* 存储不可用时不带头，避免阻塞请求 */ }
  return headers;
}

async function request(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...projectHeaders(),
    ...options.headers,
  };
  const res = await fetch(`${BASE}${path}`, { ...options, headers });
  if (!res.ok) {
    const text = await res.text();
    throw new ApiError(res.status, errorMessage(text) || res.statusText);
  }
  return res.json();
}

/**
 * FastAPI 的 4xx/5xx 响应体是 {"detail": "..."}。此前直接把原始 JSON 当 message，
 * 界面上会显示带引号和大括号的裸串（录制启动失败时尤其明显），这里解析出可读文案，
 * 非 JSON 响应仍原样返回。
 */
export function errorMessage(text) {
  const raw = String(text || '').trim();
  if (!raw) return '';
  try {
    const parsed = JSON.parse(raw);
    const detail = parsed && (parsed.detail ?? parsed.message ?? parsed.error);
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => item?.msg || JSON.stringify(item)).join('；');
    }
    if (detail) return JSON.stringify(detail);
  } catch { /* 非 JSON：按纯文本处理 */ }
  return raw;
}

export async function get(path) {
  return request(path);
}

export async function post(path, body) {
  return request(path, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function put(path, body) {
  return request(path, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

// multipart 文件上传：不设 Content-Type，让浏览器自动带 boundary
export async function upload(path, formData) {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    body: formData,
    headers: projectHeaders(),
  });
  if (!res.ok) {
    const text = await res.text();
    throw new ApiError(res.status, text || res.statusText);
  }
  return res.json();
}

export async function del(path) {
  return request(path, { method: "DELETE" });
}

// 打开 HTML/PDF 等二进制报告：先带项目身份/密码头下载，再用 Blob URL 打开，
// 避免新标签页直连时丢失 X-CaseMind-Project / X-CaseMind-Key，也兼容应用前缀。
export async function fetchDocument(path) {
  try {
    const res = await fetch(`${BASE}${path}`, { headers: projectHeaders() });
    if (!res.ok) {
      const text = await res.text();
      throw new ApiError(res.status, text || res.statusText);
    }
    const url = URL.createObjectURL(await res.blob());
    return url;
  } catch (error) {
    throw error;
  }
}

export async function openDocument(path) {
  const url = await fetchDocument(path);
  const popup = window.open(url, "_blank", "noopener,noreferrer");
  if (!popup) URL.revokeObjectURL(url);
  else window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export default { get, post, put, del, fetchDocument, openDocument };
