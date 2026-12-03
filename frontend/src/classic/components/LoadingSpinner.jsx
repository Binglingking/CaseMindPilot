import React from "react";

export default function LoadingSpinner({ message = "Loading..." }) {
  return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: "60px 0", gap: "12px" }}>
      <span className="mi" style={{ fontSize: "24px", animation: "pulse 1s infinite", color: "var(--c-primary)" }}>progress_activity</span>
      <span style={{ color: "var(--c-text-2)", fontSize: "14px" }}>{message}</span>
    </div>
  );
}
