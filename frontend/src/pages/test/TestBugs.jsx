import React, { useEffect, useState } from "react";
import { useLocation } from 'react-router-dom';
import { useApp } from "../../context/AppContext.jsx";
import { useBugs } from "../../hooks/useData.js";
import * as atp from "../../api/atp.js";
import { artifactUrl } from "../../config.js";
import PageHeader from "../../components/PageHeader.jsx";
import DialogLayer from '../../components/DialogLayer.jsx';
import AtpModelBadge from "../../components/AtpModelBadge.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

const SEVERITY_COLORS = {
  BLOCKER: "#ff4d4d", CRITICAL: "#ff8a65", MAJOR: "var(--c-warn)", MINOR: "var(--c-text-3)",
};
const STATUS_LABELS = {
  OPEN: "待处理", FIXED: "待复验", VERIFIED: "已验证", CLOSED: "已关闭", REOPENED: "已重开",
};
const NEXT_STATUS = {
  OPEN: "FIXED", FIXED: "VERIFIED", VERIFIED: "CLOSED", REOPENED: "FIXED",
};
const NEXT_LABEL = {
  FIXED: "标记已修复", VERIFIED: "标记复验通过", CLOSED: "关闭 Bug",
};

export default function TestBugs() {
  const { currentProject } = useApp();
  const { state: intent } = useLocation();
  const { bugs, loading, error, refresh } = useBugs(currentProject);
  const [detail, setDetail] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [actioning, setActioning] = useState(false);
  const [assignee, setAssignee] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");

  const openDetail = async (bug) => {
    setLoadingDetail(true);
    setDetail({ ...bug, comments: [] });
    setAssignee(bug.assignee || "");
    setNote("");
    setMessage("");
    try {
      const data = await atp.bugs.get(bug.id);
      setDetail(data);
      setAssignee(data.assignee || "");
    } catch (e) {
      setMessage(`读取详情失败：${e.message || e}`);
    } finally {
      setLoadingDetail(false);
    }
  };

  const targetBug = bugs.find(bug => bug.id === intent?.bugId);
  useEffect(() => {
    if (targetBug) openDetail(targetBug);
  }, [targetBug?.id]);

  const updateBug = async (status = "") => {
    if (!detail) return;
    setActioning(true);
    setMessage("");
    try {
      const data = await atp.bugs.update(detail.id, {
        ...(status ? { status } : {}),
        assignee,
        note,
        author: assignee || "测试人员",
      });
      const refreshed = await atp.bugs.get(detail.id);
      setDetail(refreshed);
      setNote("");
      setMessage(status ? `状态已更新为 ${STATUS_LABELS[data.status] || data.status}` : "处理人已保存");
      refresh();
    } catch (e) {
      setMessage(`操作失败：${e.message || e}`);
    } finally {
      setActioning(false);
    }
  };

  const addComment = async () => {
    if (!detail || !note.trim()) return;
    setActioning(true);
    setMessage("");
    try {
      await atp.bugs.comment(detail.id, { author: assignee || "测试人员", content: note.trim() });
      setDetail(await atp.bugs.get(detail.id));
      setNote("");
      setMessage("处理记录已添加");
      refresh();
    } catch (e) {
      setMessage(`添加记录失败：${e.message || e}`);
    } finally {
      setActioning(false);
    }
  };

  const verifyBug = async () => {
    if (!detail) return;
    setActioning(true);
    setMessage("");
    try {
      const result = await atp.bugs.verify(detail.id);
      setMessage(`已发起复验运行：${result.run_id}`);
      setDetail(await atp.bugs.get(detail.id));
      refresh();
    } catch (e) {
      setMessage(`发起复验失败：${e.message || e}`);
    } finally {
      setActioning(false);
    }
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="bug_report" />;
  if (loading) return <LoadingSpinner />;


  return (
    <>
      <PageHeader title="Bug 管理" subtitle="管理 AI 检测缺陷、修复状态和处理记录" actions={<AtpModelBadge />} />
      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {bugs.length === 0 ? (
        <EmptyState message="暂无 Bug，创建执行任务后 AI 会自动检测" icon="bug_report" />
      ) : (
        <div className="card ui-legacy-table" role="region" aria-label="数据列表" tabIndex={0} style={{ padding: 0 }}>
          <div className="folder-row head" style={{ gridTemplateColumns: "1fr 90px 90px 90px 100px", padding: "12px 16px" }}>
            <span>标题</span><span>严重程度</span><span>类型</span><span>状态</span><span>处理人</span>
          </div>
          {bugs.map(bug => (
            <button key={bug.id} className="folder-row" onClick={() => openDetail(bug)} style={{ width: "100%", border: 0, borderTop: "1px solid var(--c-border-soft)", background: "transparent", color: "var(--c-text)", textAlign: "left", gridTemplateColumns: "1fr 90px 90px 90px 100px", cursor: "pointer" }}>
              <div>
                <div style={{ fontSize: "13px", fontWeight: 500 }}>{bug.title}</div>
                <div style={{ fontSize: "11px", color: "var(--c-text-4)", marginTop: 2 }}>{bug.description?.slice(0, 80)}</div>
              </div>
              <span style={{ color: SEVERITY_COLORS[bug.severity] || "var(--c-text-3)", fontSize: 12, fontWeight: 600, fontFamily: "'Space Grotesk', monospace" }}>{bug.severity}</span>
              <span style={{ fontSize: 12, color: "var(--c-text-3)", fontFamily: "'Space Grotesk', monospace" }}>{bug.bug_type}</span>
              <StatusBadge status={bug.status} labels={STATUS_LABELS} />
              <span style={{ fontSize: 12, color: "var(--c-text-3)" }}>{bug.assignee || "未分配"}</span>
            </button>
          ))}
        </div>
      )}

      {detail && (
        <DialogLayer label="缺陷详情" onDismiss={() => setDetail(null)}>
          <div className="modal modal-plain" style={{ width: "min(780px, 94vw)", maxHeight: "86vh", overflow: "auto" }} onClick={e => e.stopPropagation()}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
              <span className="mi" style={{ color: "var(--c-bad-soft)" }}>bug_report</span>
              <h3 style={{ margin: 0, flex: 1 }}>{detail.title}</h3>
              <StatusBadge status={detail.status} labels={STATUS_LABELS} />
              <button className="icon-btn" onClick={() => setDetail(null)}><span className="mi">close</span></button>
            </div>
            {loadingDetail ? <LoadingSpinner /> : <>
              <p style={{ fontSize: 13, color: "var(--c-text-2)" }}>{detail.description || "无描述"}</p>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 12, color: "var(--c-text-3)", marginBottom: 14 }}>
                <span>严重程度：<strong style={{ color: SEVERITY_COLORS[detail.severity] }}>{detail.severity}</strong></span>
                <span>关联用例：{(detail.related_case_ids || []).join(", ") || "无"}</span>
                {detail.resolved_at && <span>修复时间：{detail.resolved_at}</span>}
                {detail.verified_run_id && <span>复验运行：{detail.verified_run_id}</span>}
              </div>
              {(detail.evidence?.screenshots || []).length > 0 && <div style={{ marginBottom: 14 }}>
                <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>证据截图</div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{detail.evidence.screenshots.map((src, index) => <a key={index} href={artifactUrl(src)} target="_blank" rel="noreferrer" className="btn-sm">截图 {index + 1}</a>)}</div>
              </div>}
              <div style={{ borderTop: "1px solid var(--c-border-soft)", paddingTop: 12 }}>
                <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>处理人</div>
                <input value={assignee} onChange={e => setAssignee(e.target.value)} placeholder="填写处理人" style={{ width: "100%", marginBottom: 8 }} />
                <textarea value={note} onChange={e => setNote(e.target.value)} placeholder="修复说明、复验结论或处理记录" rows={3} style={{ width: "100%", resize: "vertical" }} />
                {message && <div style={{ marginTop: 8, fontSize: 12, color: message.startsWith("操作失败") || message.startsWith("添加记录失败") ? "var(--c-bad-soft)" : "var(--c-ok)" }}>{message}</div>}
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
                  <button className="btn-sm" disabled={actioning} onClick={() => updateBug()}>保存处理人</button>
                  <button className="btn-sm" disabled={actioning || !note.trim()} onClick={addComment}>添加记录</button>
                  {(["OPEN", "FIXED", "REOPENED"].includes(detail.status)) && (detail.related_case_ids || []).length > 0 && <button className="btn-sm" disabled={actioning} onClick={verifyBug}>
                    <span className="mi" style={{ fontSize: 14, verticalAlign: "-2px", marginRight: 3 }}>restart_alt</span>
                    发起复验
                  </button>}
                  {NEXT_STATUS[detail.status] && <button className="btn-primary" disabled={actioning} onClick={() => updateBug(NEXT_STATUS[detail.status])}>{NEXT_LABEL[NEXT_STATUS[detail.status]]}</button>}
                  {detail.status !== "REOPENED" && <button className="btn-sm" style={{ color: "var(--c-bad-soft)" }} disabled={actioning} onClick={() => updateBug("REOPENED")}>重开 Bug</button>}
                </div>
              </div>
              <div style={{ borderTop: "1px solid var(--c-border-soft)", paddingTop: 12, marginTop: 16 }}>
                <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>处理时间线</div>
                {(detail.comments || []).length === 0 ? <div className="muted" style={{ fontSize: 12 }}>暂无处理记录</div> : detail.comments.map(item => <div key={item.id} style={{ borderLeft: "2px solid var(--c-primary)", paddingLeft: 10, margin: "8px 0", fontSize: 12 }}>
                  <div><strong>{item.author || "系统"}</strong> · {item.action} · <span className="muted">{item.created_at}</span></div>
                  <div style={{ color: "var(--c-text-2)", marginTop: 3 }}>{item.content}</div>
                </div>)}
              </div>
            </>}
          </div>
        </DialogLayer>
      )}
    </>
  );
}
