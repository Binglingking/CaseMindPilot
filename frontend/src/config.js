// 应用运行时前缀。部署路径与 Vite 的 base 一致。
// 所有 API / 静态资源都必须带这个前缀。
//
// - 生产构建时 vite 会以 config 里的 `base` 处理静态资源引用
// - JS 里手动拼接的 URL（fetch/EventSource/blob 下载等）统一用这里的常量
// - 本地开发时，vite dev server 通过 proxy 转发 `/v2/tc-lapp-casemind/api/*` → 后端 8900
export const APP_PREFIX = "/v2/tc-lapp-casemind";
export const API_BASE = `${APP_PREFIX}/api`;
export const ATP_API_BASE = `${APP_PREFIX}/api/atp`;
export const ATP_V1_API_BASE = `${APP_PREFIX}/api/v1`;

/**
 * 把后端返回的产物路径（形如 /artifacts/runs/xxx/final.png）转成可访问 URL。
 *
 * 后端返回的是**后端根路径**下的地址；前端跑在 APP_PREFIX 下（且生产 nginx
 * 只转发 /v2/tc-lapp-casemind/*），直接用会让浏览器把 /artifacts/... 当成
 * 前端静态资源 → 命中 SPA fallback 返回 index.html → 图片自然显示不出来。
 * 这里统一补上应用前缀。
 */
export function artifactUrl(path) {
  const value = String(path || "").trim();
  if (!value) return "";
  if (/^(https?:|blob:|data:)/.test(value)) return value;
  if (value.startsWith(`${APP_PREFIX}/`)) return value;
  return `${APP_PREFIX}${value.startsWith("/") ? "" : "/"}${value}`;
}
