import React from "react";

export default function SearchInput({ value, onChange, placeholder = "Search..." }) {
  return (
    <input
      type="text"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      style={{
        background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)",
        color: "var(--c-text)", padding: "8px 14px", borderRadius: "10px",
        fontSize: "13px", outline: "none", width: "240px",
      }}
      onFocus={(e) => e.target.style.borderColor = "rgba(var(--c-primary-rgb),0.5)"}
      onBlur={(e) => e.target.style.borderColor = "var(--c-border)"}
    />
  );
}
