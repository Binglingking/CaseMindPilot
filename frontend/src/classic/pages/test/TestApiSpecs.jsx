import React, { useEffect, useRef, useState } from "react";
import { useApp } from "../../../context/AppContext.jsx";
import * as atp from "../../../api/atp.js";
import EmptyState from "../../components/EmptyState.jsx";
import ErrorMessage from "../../../components/ErrorMessage.jsx";
import LoadingSpinner from "../../components/LoadingSpinner.jsx";

const METHOD_STYLE = {
  GET: "var(--c-ok)",
  POST: "var(--c-primary)",
  PUT: "var(--c-warn)",
  PATCH: "var(--c-warn)",
  DELETE: "var(--c-bad-soft)",
  HEAD: "var(--c-text-3)",
  OPTIONS: "var(--c-text-3)",
};

function pretty(value) {
  if (!value || (typeof value === "object" && Object.keys(value).length === 0)) return "—";
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function SchemaBlock({ title, value }) {
  if (!value || (typeof value === "object" && Object.keys(value).length === 0)) return null;
  return (
    <div style={{ marginTop: 12 }}>
      <div className="muted mono" style={{ fontSize: 11, marginBottom: 5 }}>{title}</div>
      <pre className="code" style={{ maxHeight: 260, overflow: "auto", margin: 0, fontSize: 12 }}>
        {pretty(value)}
      </pre>
    </div>
  );
}

/**
 * 接口文档面板：导入 OpenAPI/Swagger、浏览端点、按契约生成 API 用例。
 *
 * 作为纯组件嵌入「API 用例」页的第二个 Tab；生成结果是待确认的 API 用例，
 * 通过 onGenerated 回调通知外层切回用例 Tab。
 */
export default function ApiSpecsPanel({ onGenerated }) {
  const { currentProject } = useApp();
  const [specs, setSpecs] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [selectedEndpoint, setSelectedEndpoint] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [showImport, setShowImport] = useState(false);
  const [mode, setMode] = useState("file");
  const [content, setContent] = useState("");
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [file, setFile] = useState(null);
  const [importing, setImporting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [message, setMessage] = useState("");
  const fileRef = useRef(null);

  const selected = specs.find(item => item.id === selectedId) || null;

  const refresh = async () => {
    if (!currentProject) {
      setSpecs([]);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const rows = await atp.apiSpecs.list(currentProject);
      setSpecs(rows || []);
      setSelectedId(existing => {
        if (existing && (rows || []).some(item => item.id === existing)) return existing;
        return rows?.[0]?.id || "";
      });
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { refresh(); }, [currentProject]);

  useEffect(() => {
    setSelectedEndpoint(selected?.endpoints?.[0] || null);
  }, [selectedId]);

  const resetImport = () => {
    setContent("");
    setUrl("");
    setName("");
    setFile(null);
    if (fileRef.current) fileRef.current.value = "";
  };

  const submitImport = async () => {
    if (mode === "file" && !file) {
      setMessage("请选择 .json、.yaml 或 .yml 接口文档");
      return;
    }
    if (mode === "content" && !content.trim()) {
      setMessage("请粘贴 OpenAPI / Swagger JSON 或 YAML");
      return;
    }
    if (mode === "url" && !url.trim()) {
      setMessage("请输入接口文档 URL");
      return;
    }
    setImporting(true);
    setMessage("");
    try {
      let result;
      if (mode === "file") result = await atp.apiSpecs.importFile(currentProject, file, name.trim());
      if (mode === "content") result = await atp.apiSpecs.importContent({ project_id: currentProject, name: name.trim(), content });
      if (mode === "url") result = await atp.apiSpecs.importUrl({ project_id: currentProject, name: name.trim(), url: url.trim() });
      setMessage(`导入成功：${result.name}（${result.endpoint_count} 个端点）`);
      setShowImport(false);
      resetImport();
      await refresh();
      setSelectedId(result.id);
    } catch (e) {
      setMessage(`导入失败：${e.message || e}`);
    } finally {
      setImporting(false);
    }
  };

  const generateCases = async () => {
    if (!selected || !selectedEndpoint) return;
    setGenerating(true);
    setMessage("");
    try {
      const result = await atp.apiSpecs.generateCases(selected.id, {
        endpoint_ids: [selectedEndpoint.id],
      });
      setMessage(`已生成 ${result.count} 条 API 用例（待确认草稿），请在「API 用例」页确认后再执行。`);
      onGenerated?.(result);
    } catch (e) {
      setMessage(`生成失败：${e.message || e}`);
    } finally {
      setGenerating(false);
    }
  };

  if (!currentProject) return <EmptyState message="请先选择一个项目" icon="api" />;
  if (loading && !specs.length) return <LoadingSpinner />;

  return (
    <>
      <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 12 }}>
        <button className="btn-primary" onClick={() => { setShowImport(true); setMessage(""); }}>
          <span className="mi" style={{ fontSize: 16, verticalAlign: "-3px", marginRight: 4 }}>upload_file</span>
          导入接口文档
        </button>
      </div>

      {error && <ErrorMessage message={error} onRetry={refresh} />}
      {message && <div style={{ marginBottom: 12, color: message.startsWith("导入失败") ? "var(--c-bad-soft)" : "var(--c-ok)", fontSize: 13 }}>{message}</div>}

      {showImport && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 15 }}>导入 OpenAPI / Swagger 文档</h3>
            <button className="btn-sm" onClick={() => { setShowImport(false); resetImport(); }}>关闭</button>
          </div>
          <div style={{ display: "flex", gap: 6, marginBottom: 12 }}>
            {[['file', '上传文件'], ['content', '粘贴内容'], ['url', '文档 URL']].map(([key, label]) => (
              <button key={key} className="btn-sm" onClick={() => setMode(key)} style={{ color: mode === key ? "var(--c-primary)" : undefined }}>
                {label}
              </button>
            ))}
          </div>
          <input value={name} onChange={e => setName(e.target.value)} placeholder="显示名称（可选，默认取文档 title）" style={{ width: "100%", marginBottom: 10 }} />
          {mode === "file" && <input ref={fileRef} type="file" accept=".json,.yaml,.yml,application/json,application/yaml,text/yaml" onChange={e => setFile(e.target.files?.[0] || null)} />}
          {mode === "content" && <textarea value={content} onChange={e => setContent(e.target.value)} rows={10} placeholder="粘贴 OpenAPI 3 / Swagger 2 JSON 或 YAML" style={{ width: "100%", fontFamily: "monospace", fontSize: 12 }} />}
          {mode === "url" && <input value={url} onChange={e => setUrl(e.target.value)} placeholder="https://example.com/openapi.json" style={{ width: "100%" }} />}
          <div style={{ marginTop: 12 }}>
            <button className="btn-primary" disabled={importing} onClick={submitImport}>{importing ? "导入中…" : "解析并导入"}</button>
          </div>
        </div>
      )}

      {specs.length === 0 ? (
        <EmptyState message="暂无接口文档。导入 OpenAPI 或 Swagger 后即可基于真实契约生成 API 用例。" icon="api" />
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 0.8fr) minmax(300px, 1.2fr) minmax(340px, 1.4fr)", gap: 14, alignItems: "start" }}>
          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div className="folder-row head" style={{ padding: "10px 14px" }}>接口文档</div>
            {specs.map(spec => (
              <button key={spec.id} onClick={() => setSelectedId(spec.id)} style={{ width: "100%", textAlign: "left", border: 0, borderTop: "1px solid var(--c-border-soft)", background: selectedId === spec.id ? "rgba(var(--c-primary-rgb),0.10)" : "transparent", color: "var(--c-text)", padding: "12px 14px", cursor: "pointer" }}>
                <div style={{ fontSize: 13, fontWeight: 600 }}>{spec.name}</div>
                <div className="muted mono" style={{ fontSize: 11, marginTop: 3 }}>{spec.spec_format} · {spec.version || "未标版本"} · {spec.endpoint_count} 端点</div>
              </button>
            ))}
          </div>

          <div className="card" style={{ padding: 0, overflow: "hidden" }}>
            <div className="folder-row head" style={{ padding: "10px 14px" }}>端点清单</div>
            {(selected?.endpoints || []).map(endpoint => (
              <button key={endpoint.id} onClick={() => setSelectedEndpoint(endpoint)} style={{ width: "100%", textAlign: "left", border: 0, borderTop: "1px solid var(--c-border-soft)", background: selectedEndpoint?.id === endpoint.id ? "rgba(var(--c-primary-rgb),0.10)" : "transparent", color: "var(--c-text)", padding: "10px 14px", cursor: "pointer" }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span className="mono" style={{ fontSize: 11, color: METHOD_STYLE[endpoint.method] || "var(--c-text-3)", fontWeight: 700, minWidth: 44 }}>{endpoint.method}</span>
                  <span className="mono" style={{ fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{endpoint.path}</span>
                </div>
                {(endpoint.summary || endpoint.description) && <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>{endpoint.summary || endpoint.description}</div>}
              </button>
            ))}
          </div>

          <div className="card">
            {selectedEndpoint ? (
              <>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="mono" style={{ color: METHOD_STYLE[selectedEndpoint.method] || "var(--c-text-3)", fontWeight: 700 }}>{selectedEndpoint.method}</span>
                  <span className="mono" style={{ fontSize: 14 }}>{selectedEndpoint.path}</span>
                </div>
                {(selectedEndpoint.summary || selectedEndpoint.description) && <p className="muted" style={{ fontSize: 12 }}>{selectedEndpoint.summary || selectedEndpoint.description}</p>}
                {(selectedEndpoint.parameters || []).length > 0 && (
                  <div style={{ marginTop: 12 }}>
                    <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>参数</div>
                    {(selectedEndpoint.parameters || []).map(param => (
                      <div key={`${param.in}-${param.name}`} style={{ borderTop: "1px solid var(--c-border-soft)", padding: "7px 0", fontSize: 12 }}>
                        <span className="tag" style={{ marginRight: 6 }}>{param.in}</span>
                        <span className="mono">{param.name}</span>{param.required && <span style={{ color: "var(--c-bad-soft)", marginLeft: 5 }}>*</span>}
                        {param.description && <span className="muted" style={{ marginLeft: 8 }}>{param.description}</span>}
                      </div>
                    ))}
                  </div>
                )}
                <SchemaBlock title={`请求体${selectedEndpoint.request_body?.content_type ? ` · ${selectedEndpoint.request_body.content_type}` : ""}`} value={selectedEndpoint.request_body} />
                <SchemaBlock title="响应" value={selectedEndpoint.responses} />
                <div style={{ marginTop: 16, borderTop: "1px solid var(--c-border-soft)", paddingTop: 12 }}>
                  <div className="muted mono" style={{ fontSize: 11, marginBottom: 6 }}>基于契约生成 API 用例</div>
                  <button className="btn-primary" disabled={generating} onClick={generateCases}>
                    <span className="mi" style={{ fontSize: 15, verticalAlign: "-3px", marginRight: 4 }}>auto_awesome</span>
                    {generating ? "生成中…" : "生成 API 用例"}
                  </button>
                  <div className="muted" style={{ fontSize: 11, marginTop: 6 }}>
                    请求的 path/body/断言由模型依契约推断，属 AI 产物 → 生成后进「待确认」，确认后才可执行。
                  </div>
                </div>
              </>
            ) : <EmptyState message="选择一个端点查看契约" icon="code" />}
          </div>
        </div>
      )}
    </>
  );
}
