import React from "react";

export default function EmptyState({ message, action, onAction, icon = "inbox" }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", padding: "60px 0", color: "var(--c-text-3)", gap: "12px" }}>
      <span className="mi" style={{ fontSize: "48px", color: "var(--c-scroll)" }}>{icon}</span>
      <span style={{ fontSize: "14px" }}>{message || "No data yet"}</span>
      {action && onAction && (
        <button className="btn-primary" onClick={onAction} style={{ marginTop: "4px" }}>{action}</button>
      )}
    </div>
  );
}
