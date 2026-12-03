const statuses = {
  PENDING: ['待审核', 'gray'], APPROVED: ['已审核', 'green'], REJECTED: ['已驳回', 'red'],
  DRAFT: ['草稿', 'gray'], PARSED: ['已解析', 'blue'], CONFIRMED: ['已确认', 'green'],
  RUNNING: ['运行中', 'blue'], QUEUED: ['排队中', 'amber'], PASSED: ['已通过', 'green'],
  FAILED: ['有失败', 'red'], CANCELED: ['已取消', 'gray'], BLOCKED: ['阻塞', 'red'],
  READY: ['可执行', 'green'], SCRIPT_PENDING_REVIEW: ['脚本待审', 'amber'],
  PENDING_CONFIRM: ['待确认', 'amber'], MANUAL_ONLY: ['仅手工', 'gray'],
  VERIFIED: ['已验证', 'violet'], OPEN: ['待处理', 'red'], CLOSED: ['已关闭', 'gray'],
};

export default function StatusBadge({ status, labels }) {
  const [label, tone] = statuses[status] || [status || '未知', 'gray'];
  return <span className="ui-pill ui-pill-dot" data-tone={tone}>{labels?.[status] || label}</span>;
}
