import React, { useEffect, useState, useRef } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import { useChat } from "../../../hooks/useData.js";
import AiModelSelect, { useScopedLLM } from "../../../components/AiModelSelect.jsx";
import PageHeader from "../../components/PageHeader.jsx";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

const QUICK_SUGGESTIONS = [
  { label: "如何开始测试？", text: "如何开始一个测试项目？" },
  { label: "风险驱动测试", text: "什么是风险驱动测试？" },
  { label: "接入 CI/CD", text: "如何接入 CI/CD 自动测试？" },
  { label: "用例自愈", text: "选择器失效了怎么办？" },
  { label: "分析失败", text: "分析失败原因" },
  { label: "推荐回归", text: "推荐回归用例" },
  { label: "开启功能", text: "如何开启高级功能？" },
  { label: "执行用例", text: "执行已审核用例" },
];

export default function TestChat() {
  const { currentProject } = useApp();
  const [llm, selectedModel, setSelectedModel, defaultModel] = useScopedLLM("atp-chat");
  const { send, loading, history, refreshHistory } = useChat(currentProject, selectedModel);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const bottomRef = useRef(null);

  useEffect(() => {
    if (currentProject) {
      refreshHistory();
    }
  }, [currentProject]);

  useEffect(() => {
    if (history && history.length > 0) setMessages(history);
  }, [history]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleSend = async (confirmToken) => {
    const isConfirm = !!confirmToken;
    if (!input.trim() && !isConfirm) return;
    const msgText = isConfirm ? "确认执行" : input;
    const userMsg = { role: "user", message: msgText, created_at: new Date().toISOString() };
    setMessages(prev => [...prev, userMsg]);
    const sent = isConfirm ? msgText : input;
    setInput("");
    try {
      const resp = await send(sent, confirmToken || null);
      const aiMsg = {
        role: "assistant",
        message: resp.reply,
        intent: resp.intent,
        references: resp.references || [],
        confirmation: resp.confirmation || null,
        requires_confirmation: resp.requires_confirmation || false,
        tool_log: resp.tool_log || null,
        created_at: new Date().toISOString(),
      };
      setMessages(prev => [...prev, aiMsg]);
    } catch {
      setMessages(prev => [...prev, { role: "assistant", message: "抱歉，请求处理失败，请重试。", created_at: new Date().toISOString() }]);
    }
  };

  const handleSendWithText = (text) => {
    setInput(text);
    // 直接发送，绕过 input 状态更新延迟
    const userMsg = { role: "user", message: text, created_at: new Date().toISOString() };
    setMessages(prev => [...prev, userMsg]);
    send(text, null).then(resp => {
      const aiMsg = {
        role: "assistant",
        message: resp.reply,
        intent: resp.intent,
        references: resp.references || [],
        confirmation: resp.confirmation || null,
        requires_confirmation: resp.requires_confirmation || false,
        tool_log: resp.tool_log || null,
        created_at: new Date().toISOString(),
      };
      setMessages(prev => [...prev, aiMsg]);
    }).catch(() => {
      setMessages(prev => [...prev, { role: "assistant", message: "抱歉，请求处理失败，请重试。", created_at: new Date().toISOString() }]);
    });
  };

  const handleConfirm = (msg) => {
    if (msg.confirmation?.token) {
      handleSend(msg.confirmation.token);
    }
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="forum" />;

  return (
    <>
      <PageHeader title="测试助手" subtitle="全面了解平台功能，查询测试数据，执行测试操作。与 CaseMind 共享 AI 授权。" />
      <div className="card" style={{ height: "calc(100vh - 220px)", display: "flex", flexDirection: "column" }}>
        <div style={{ flex: 1, overflow: "auto", padding: "12px 0" }}>
          {messages.length === 0 && (
            <div style={{ textAlign: "center", padding: "20px" }}>
              <EmptyState message="我是测试助手，可以帮你了解平台功能、查询测试数据、执行测试操作" icon="forum" />
              <div style={{ marginTop: "16px", display: "flex", gap: "8px", flexWrap: "wrap", justifyContent: "center" }}>
                {QUICK_SUGGESTIONS.map((s, i) => (
                  <button
                    key={i}
                    className="btn-sm"
                    onClick={() => handleSendWithText(s.text)}
                    style={{
                      borderColor: "rgba(var(--c-primary-rgb),0.2)",
                      color: "var(--c-primary)",
                      fontSize: "12px",
                      padding: "4px 12px",
                    }}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((msg, i) => (
            <div key={i} className={`chat-bubble ${msg.role}`} style={{
              marginBottom: "12px", padding: "10px 14px", borderRadius: "12px",
              background: msg.role === "user" ? "rgba(var(--c-primary-deep-rgb),0.2)" : "rgba(var(--c-card-rgb),0.6)",
              borderLeft: msg.role === "assistant" ? "3px solid var(--c-primary-deep)" : "none",
              fontSize: "13px", lineHeight: 1.6,
            }}>
              <div style={{ color: "var(--c-text)" }}>{msg.message}</div>
              {msg.references && msg.references.length > 0 && (
                <div style={{ marginTop: "8px", display: "flex", gap: "6px", flexWrap: "wrap" }}>
                  {msg.references.map((ref, j) => (
                    <span key={j} style={{ fontSize: "11px", padding: "2px 8px", borderRadius: "6px", background: "rgba(var(--c-primary-rgb),0.1)", color: "var(--c-primary)", border: "1px solid rgba(var(--c-primary-rgb),0.2)", cursor: "pointer" }}>
                      {ref.title || ref.type}
                    </span>
                  ))}
                </div>
              )}
              {msg.requires_confirmation && msg.confirmation && (
                <div style={{ marginTop: "8px" }}>
                  <button
                    className="btn-primary"
                    onClick={() => handleConfirm(msg)}
                    style={{ fontSize: "12px", padding: "6px 14px" }}
                  >
                    确认执行
                  </button>
                  <span style={{ fontSize: "11px", color: "var(--c-text-4)", marginLeft: "8px" }}>
                    {msg.confirmation.impact ? `将影响 ${msg.confirmation.impact["用例数"] || "?"} 条用例` : ""}
                  </span>
                </div>
              )}
              {msg.tool_log && msg.tool_log.intent && (
                <div style={{ fontSize: "10px", color: "var(--c-primary-deep)", marginTop: "4px", fontFamily: "'Space Grotesk', monospace" }}>
                  [{msg.tool_log.intent}] {msg.tool_log.reference_count} refs {msg.tool_log.write_executed ? "✓ executed" : ""}
                </div>
              )}
              <div style={{ fontSize: "10px", color: "var(--c-text-4)", marginTop: "4px", fontFamily: "'Space Grotesk', monospace" }}>
                {msg.created_at ? new Date(msg.created_at).toLocaleTimeString() : ""}
              </div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>
        <div style={{ display: "flex", gap: "8px", borderTop: "1px solid var(--c-border-soft)", paddingTop: "10px" }}>
          <input
            type="text" value={input} onChange={e => setInput(e.target.value)}
            onKeyDown={e => e.key === "Enter" && handleSend()}
            placeholder="输入消息..."
            style={{ flex: 1, background: "rgba(var(--c-deep-rgb),0.6)", border: "1px solid var(--c-border)", color: "var(--c-text)", padding: "10px 14px", borderRadius: "10px", fontSize: "13px", outline: "none" }}
          />
          <button className="btn-primary" onClick={handleSend} disabled={loading}>
            {loading ? <span className="mi" style={{ animation: "pulse 1s infinite" }}>pending</span> : <span className="mi">send</span>}
          </button>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", paddingTop: "6px", flexWrap: "wrap", gap: "8px" }}>
          <span style={{ fontSize: "12px", color: "var(--c-text-3)" }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>model_training</span>
            {llm.model || "未配置模型"}
          </span>
          <AiModelSelect
            value={selectedModel}
            onChange={setSelectedModel}
            defaultModel={defaultModel}
            disabled={loading}
            title="选择本次对话模型"
          />
        </div>
      </div>
    </>
  );
}
