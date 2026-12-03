// 通用分页条：合计/当前区间 + 每页大小 + 上下页（样式与 Results.jsx 分页一致）
export default function PaginBar({ total, page, pageSize, onPage, onPageSize, unit }) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(total, page * pageSize);
  return (
    <div className="ui-pagination">
      <span>合计 {total} {unit} · 当前 {start}-{end}</span>
      <span className="ui-actions">
        <span>每页</span>
        <select aria-label="每页条数" value={pageSize} onChange={e => { onPageSize(Number(e.target.value)); onPage(1); }}>
          {[10, 20, 50].map(n => <option key={n} value={n}>{n}</option>)}
        </select>
        <button className="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>上一页</button>
        <span>{page} / {totalPages}</span>
        <button className="ghost" disabled={page >= totalPages} onClick={() => onPage(page + 1)}>下一页</button>
      </span>
    </div>
  );
}
