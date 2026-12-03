import React from "react";

const STATUS_COLORS = {
  PENDING: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)", label: "待审核" },
  APPROVED: { bg: "rgba(var(--c-ok-rgb),0.12)", fg: "var(--c-ok)", label: "已审核" },
  REJECTED: { bg: "rgba(var(--c-bad-soft-rgb),0.12)", fg: "var(--c-bad-soft)", label: "已驳回" },
  DRAFT: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)", label: "草稿" },
  PARSED: { bg: "rgba(var(--c-primary-rgb),0.12)", fg: "var(--c-primary)", label: "已解析" },
  CONFIRMED: { bg: "rgba(var(--c-ok-rgb),0.12)", fg: "var(--c-ok)", label: "已确认" },
  RUNNING: { bg: "rgba(var(--c-warn-rgb),0.15)", fg: "var(--c-warn)", label: "运行中" },
  QUEUED: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)", label: "排队中" },
  PASSED: { bg: "rgba(var(--c-ok-rgb),0.12)", fg: "var(--c-ok)", label: "通过" },
  FAILED: { bg: "rgba(var(--c-bad-soft-rgb),0.12)", fg: "var(--c-bad-soft)", label: "失败" },
  CANCELED: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)", label: "已取消" },
  BLOCKED: { bg: "rgba(var(--c-bad-soft-rgb),0.12)", fg: "var(--c-bad-soft)", label: "阻塞" },
  READY: { bg: "rgba(var(--c-ok-rgb),0.12)", fg: "var(--c-ok)", label: "可执行" },
  SCRIPT_PENDING_REVIEW: { bg: "rgba(var(--c-warn-rgb),0.15)", fg: "var(--c-warn)", label: "脚本待审" },
  VERIFIED: { bg: "rgba(var(--c-ok-rgb),0.12)", fg: "var(--c-ok)", label: "已验证" },
  OPEN: { bg: "rgba(var(--c-bad-soft-rgb),0.12)", fg: "var(--c-bad-soft)", label: "待处理" },
  CLOSED: { bg: "rgba(181,175,189,0.12)", fg: "var(--c-text-3)", label: "已关闭" },
};

export default function StatusBadge({ status, labels }) {
  const c = STATUS_COLORS[status] || STATUS_COLORS["DRAFT"];
  const label = (labels && labels[status]) || c.label;
  return (
    <span style={{
      display: "inline-block", padding: "2px 10px", borderRadius: "8px",
      background: c.bg, color: c.fg, fontSize: "12px", fontWeight: 600,
      fontFamily: "'Space Grotesk', monospace", letterSpacing: "0.06em",
    }}>
      {label}
    </span>
  );
}
