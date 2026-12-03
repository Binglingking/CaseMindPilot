import React from "react";

export default function ErrorMessage({ message, onRetry }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: "12px", padding: "20px", background: "rgba(var(--c-bad-strong-rgb),0.1)", border: "1px solid rgba(var(--c-bad-strong-rgb),0.25)", borderRadius: "12px", color: "var(--c-bad-soft)", fontSize: "13px" }}>
      <span className="mi">error</span>
      <span style={{ flex: 1 }}>{message || "请求失败，请稍后重试"}</span>
      {onRetry && (
        <button className="btn-sm" onClick={onRetry} style={{ color: "var(--c-bad-soft)", borderColor: "rgba(var(--c-bad-strong-rgb),0.4)" }}>
          重试
        </button>
      )}
    </div>
  );
}
