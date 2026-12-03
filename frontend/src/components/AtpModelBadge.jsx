import React, { useEffect, useState } from "react";
import * as atp from "../api/atp.js";

// 模块级短缓存：多个 AI 页面挂载不重复请求（10s TTL）
let _cache = { data: null, at: 0 };
const CACHE_TTL_MS = 10_000;

/**
 * 「当前模型」徽标 — 显示 AITestPilot 后端 AI 功能
 * （需求解析、用例生成、脚本生成、失败诊断、聚类等）实际将使用的模型。
 * 数据来自 GET /api/atp/settings/llm（不含 API Key 明文）。
 */
export default function AtpModelBadge() {
  const [model, setModel] = useState(() => _cache.data?.model || "");

  useEffect(() => {
    let alive = true;
    if (_cache.data && Date.now() - _cache.at < CACHE_TTL_MS) {
      setModel(_cache.data.model || "");
      return () => { alive = false; };
    }
    atp.settings.getLlm()
      .then(r => {
        _cache = { data: r || {}, at: Date.now() };
        if (alive) setModel(r?.model || "");
      })
      .catch(() => {
        if (alive) setModel("");
      });
    return () => { alive = false; };
  }, []);

  return (
    <span
      title="AITestPilot 的 AI 功能（需求解析、用例生成、脚本生成、失败诊断、Bug 聚类等）当前使用的模型，可在「设置」页修改"
      style={{
        display: "inline-flex", alignItems: "center", gap: 6,
        padding: "4px 10px", borderRadius: 8, fontSize: 12,
        border: "1px solid var(--c-border)",
        background: "rgba(var(--c-primary-rgb),0.08)",
        color: "var(--c-text-3)",
        whiteSpace: "nowrap",
      }}
    >
      <span className="mi" style={{ fontSize: 14 }} aria-hidden="true">model_training</span>
      当前模型：{model || "未配置"}
    </span>
  );
}
