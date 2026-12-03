import React from "react";

export default function ConfirmDialog({ open, title, message, onConfirm, onCancel }) {
  if (!open) return null;
  return (
    <div style={{
      position: "fixed", inset: 0, zIndex: 900,
      background: "rgba(var(--c-shadow-rgb),0.6)", backdropFilter: "blur(4px)",
      display: "flex", alignItems: "center", justifyContent: "center",
    }} onClick={onCancel}>
      <div className="card" style={{ maxWidth: "420px", width: "100%" }} onClick={(e) => e.stopPropagation()}>
        <h3 style={{ fontSize: "16px", fontWeight: 700, margin: "0 0 8px" }}>{title || "Confirm"}</h3>
        <p style={{ color: "var(--c-text-2)", fontSize: "13px", lineHeight: 1.6, marginBottom: "20px" }}>{message}</p>
        <div style={{ display: "flex", gap: "10px", justifyContent: "flex-end" }}>
          <button className="btn-sm" onClick={onCancel}>Cancel</button>
          <button className="btn-primary" onClick={onConfirm}>Confirm</button>
        </div>
      </div>
    </div>
  );
}
