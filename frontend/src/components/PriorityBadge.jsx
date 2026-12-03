import React from "react";

const PRIORITY_COLORS = {
  P0: { bg: "rgba(var(--c-bad-soft-rgb),0.15)", fg: "var(--c-bad-soft)" },
  P1: { bg: "rgba(var(--c-warn-rgb),0.15)", fg: "var(--c-warn)" },
  P2: { bg: "rgba(var(--c-primary-rgb),0.12)", fg: "var(--c-primary)" },
  P3: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)" },
};

export default function PriorityBadge({ priority }) {
  const c = PRIORITY_COLORS[priority] || PRIORITY_COLORS["P2"];
  return (
    <span style={{
      display: "inline-block", padding: "2px 10px", borderRadius: "8px",
      background: c.bg, color: c.fg, fontSize: "12px", fontWeight: 600,
      fontFamily: "'Space Grotesk', monospace", letterSpacing: "0.06em",
    }}>
      {priority}
    </span>
  );
}
