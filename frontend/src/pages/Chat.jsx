import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { api } from '../api.js';
import { BookOpen, ChevronDown, CircleHelp, ClipboardCheck, FileSearch, History, ListPlus, MessageSquare, Network, Plus, Sparkles } from 'lucide-react';
import { Glyph, PanelHeading, SectionNav } from '../components/Workspace.jsx';
import PageHeader from '../components/PageHeader.jsx';
import {
  useProject, useChats, newChat, useLast, getStreamOutput,
} from '../store.js';
import AiModelSelect, { useScopedLLM } from '../components/AiModelSelect.jsx';
import UnitDraftCard from '../components/UnitDraftCard.jsx';
import ReqOutlineCard from '../components/ReqOutlineCard.jsx';
import UnitReviewCard from '../components/UnitReviewCard.jsx';
import CaseReviewCard from '../components/CaseReviewCard.jsx';
import BatchProgressCard from '../components/BatchProgressCard.jsx';
import BatchResultCard from '../components/BatchResultCard.jsx';
import BatchUnitPreview from '../components/BatchUnitPreview.jsx';
import { useExportNameDialog } from '../components/ExportNameDialog.jsx';
import FilePickers from '../components/FilePickers.jsx';
import { upsertBatchTask, setBatchProgress, finishTask, upsertTask, updateTask } from '../taskCenter.js';

const MAX_IMAGE_SIZE_MB = 10;
const ALLOWED_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
const ALLOWED_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.gif', '.webp']);

// 任务中心展示名（bug单#22，与后端 _MODE_LABELS 一致）
const CHAT_MODE_LABELS = {
  qa: 'AI 问答', chat: 'AI 对话', testcase: '生成测试用例',
  xmind: '生成 XMind', req_analysis: '需求分析',
};

function splitThinking(text) {
  if (!text) return { thinking: '', answer: '' };
  const re = /<think(?:ing)?>([\s\S]*?)<\/think(?:ing)?>/gi;
  let thinking = '';
  const answer = text.replace(re, (_, g1) => { thinking += (thinking ? '\n\n' : '') + g1.trim(); return ''; }).trim();
  return { thinking, answer };
}

// 需求分析问题的类型/严重程度中文标签与颜色
const TYPE_CONFIG = {
  conflict: { label: '矛盾冲突', color: '#e74c3c', bg: 'rgba(231,76,60,0.12)' },
  omission: { label: '遗漏缺失', color: '#e67e22', bg: 'rgba(230,126,34,0.12)' },
  logic_flaw: { label: '逻辑漏洞', color: '#c0392b', bg: 'rgba(192,57,43,0.12)' },
  risk: { label: '风险识别', color: '#e74c3c', bg: 'rgba(231,76,60,0.12)' },
  ambiguity: { label: '歧义模糊', color: '#8e44ad', bg: 'rgba(142,68,173,0.12)' },
  suggestion: { label: '建议改进', color: '#2980b9', bg: 'rgba(41,128,185,0.12)' },
};
const SEV_CONFIG = {
  high: { label: '高', color: '#e74c3c', bg: 'rgba(231,76,60,0.18)' },
  medium: { label: '中', color: '#e67e22', bg: 'rgba(230,126,34,0.18)' },
  low: { label: '低', color: '#2980b9', bg: 'rgba(41,128,185,0.18)' },
};

function ReqAnalysisCard({ data, onDownloadPDF }) {
  const { summary, statistics, issues } = data || {};
  const stats = statistics || {};
  const issueList = issues || [];
  const [downloading, setDownloading] = useState(false);

  async function handleDownload() {
    setDownloading(true);
    try {
      await onDownloadPDF();
    } catch (e) {
      alert('PDF 下载失败：' + (e.message || e));
    }
    setDownloading(false);
  }

  return (
    <div style={{ fontFamily: '"Space Grotesk", "Manrope", sans-serif' }}>
      {/* 头部 */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        marginBottom: 16, paddingBottom: 12,
        borderBottom: '1px solid var(--c-border-soft)',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span className="mi" style={{ fontSize: 22, color: 'var(--c-primary)' }}>assignment</span>
          <span style={{ fontSize: 16, fontWeight: 700, color: 'var(--c-text)' }}>需求分析报告</span>
        </div>
        <button
          className="primary"
          onClick={handleDownload}
          disabled={downloading}
          style={{ fontSize: 12, padding: '6px 14px' }}
        >
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>
            {downloading ? 'hourglass_top' : 'download'}
          </span>
          {downloading ? '生成中…' : '下载 PDF'}
        </button>
      </div>

      {/* 统计卡片 */}
      <div style={{
        display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10, marginBottom: 20,
      }}>
        {['high', 'medium', 'low'].map(sev => {
          const cfg = SEV_CONFIG[sev];
          return (
            <div key={sev} style={{
              background: cfg.bg, borderRadius: 12, padding: '14px 12px',
              textAlign: 'center', border: `1px solid ${cfg.color}22`,
            }}>
              <div style={{ fontSize: 26, fontWeight: 700, color: cfg.color }}>
                {stats[sev] || 0}
              </div>
              <div style={{ fontSize: 11, color: cfg.color, marginTop: 2 }}>
                {sev === 'high' ? '高风险' : sev === 'medium' ? '中风险' : '低风险'}
              </div>
            </div>
          );
        })}
      </div>

      {/* 总体评价 */}
      {summary && (
        <div style={{
          background: 'rgba(var(--c-primary-rgb),0.06)', borderRadius: 12,
          padding: 14, marginBottom: 20, border: '1px solid var(--c-border-soft)',
        }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--c-primary)', marginBottom: 6 }}>
            总体评价
          </div>
          <div style={{ fontSize: 13, color: 'var(--c-text-3)', lineHeight: 1.7 }}>{summary}</div>
        </div>
      )}

      {/* 问题列表 */}
      {issueList.length > 0 && (
        <div>
          <div style={{
            fontSize: 13, fontWeight: 600, color: 'var(--c-text-4)', marginBottom: 12,
          }}>
            发现 {issueList.length} 个问题
          </div>
          {issueList.map((issue, i) => {
            const tcfg = TYPE_CONFIG[issue.type] || TYPE_CONFIG.suggestion;
            const scfg = SEV_CONFIG[issue.severity] || SEV_CONFIG.low;
            return (
              <div key={issue.id || i} style={{
                background: '#1b1920', borderRadius: 12, padding: 16,
                marginBottom: 10, border: '1px solid var(--c-border-soft)',
                borderLeft: `3px solid ${scfg.color}`,
              }}>
                {/* 标题行 */}
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10,
                  flexWrap: 'wrap',
                }}>
                  <span style={{
                    fontSize: 10, fontWeight: 600, color: 'var(--c-border-strong)',
                    fontFamily: '"Space Grotesk", monospace',
                  }}>
                    {issue.id || `ISS-${String(i + 1).padStart(3, '0')}`}
                  </span>
                  <span style={{
                    fontSize: 10, padding: '1px 8px', borderRadius: 4,
                    background: tcfg.bg, color: tcfg.color, fontWeight: 600,
                  }}>
                    {tcfg.label}
                  </span>
                  <span style={{
                    fontSize: 10, padding: '1px 8px', borderRadius: 4,
                    background: scfg.bg, color: scfg.color, fontWeight: 600,
                  }}>
                    {scfg.label}风险
                  </span>
                </div>
                {/* 标题 */}
                <div style={{
                  fontSize: 14, fontWeight: 700, color: scfg.color, marginBottom: 8,
                }}>
                  {issue.title || '（无标题）'}
                </div>
                {/* 详情 */}
                {issue.description && (
                  <InfoRow icon="subject" label="问题描述" text={issue.description} />
                )}
                {issue.location && (
                  <InfoRow icon="location_on" label="所在位置" text={issue.location} color="var(--c-text-4)" />
                )}
                {issue.impact && (
                  <InfoRow icon="warning" label="影响分析" text={issue.impact} color="var(--c-warn)" />
                )}
                {issue.suggestion && (
                  <InfoRow icon="lightbulb" label="改进建议" text={issue.suggestion} color="var(--c-ok)" italic />
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* 无问题 */}
      {issueList.length === 0 && (
        <div style={{ textAlign: 'center', padding: 20, color: 'var(--c-text-4)', fontSize: 13 }}>
          未发现明显问题，文档质量良好。
        </div>
      )}
    </div>
  );
}

function InfoRow({ icon, label, text, color = 'var(--c-text-3)', italic = false }) {
  return (
    <div style={{ marginBottom: 6, display: 'flex', gap: 6 }}>
      <span className="mi" style={{
        fontSize: 13, color: 'var(--c-border-strong)', marginTop: 1, flexShrink: 0,
      }}>{icon}</span>
      <div>
        <span style={{ fontSize: 10, color: 'var(--c-border-strong)', fontWeight: 600 }}>{label}</span>
        <div style={{
          fontSize: 12, color, lineHeight: 1.6, marginTop: 1,
          fontStyle: italic ? 'italic' : 'normal',
        }}>
          {text}
        </div>
      </div>
    </div>
  );
}

function ArtifactActions({ project, artifact }) {
  const navigate = useNavigate();
  const [requestExportName, exportDialog] = useExportNameDialog();
  if (!project || !artifact?.kind) return null;

  function download() {
    if (artifact.kind === 'testcase') {
      const def = artifact.filename.replace(/\.[^.]+$/, '.xlsx');
      requestExportName(def, (name) => api.exportOutputExcel(project, 'testcase', artifact.filename, name));
    } else if (artifact.kind === 'xmind') {
      requestExportName(artifact.filename, (name) => api.downloadOutput(project, 'xmind', artifact.filename, name));
    } else if (artifact.kind === 'req_analysis') {
      const pdfName = artifact.pdfFilename || artifact.filename;
      requestExportName(pdfName, (name) => api.downloadOutput(project, 'req_analysis', pdfName, name));
    }
  }

  // bug单#15：直接下载 .xmind 文件（后端把 Markdown 打包为 XMind Zen 结构）
  function downloadXmindFile() {
    const def = artifact.filename.replace(/\.(md|markdown|txt)$/i, '.xmind');
    requestExportName(def, (name) => api.downloadXmind(project, artifact.filename, name));
  }

  function openInLibrary() {
    const previewName = artifact.kind === 'req_analysis'
      ? (artifact.pdfFilename || artifact.filename)
      : artifact.filename;
    navigate(`/results?kind=${encodeURIComponent(artifact.kind)}&name=${encodeURIComponent(previewName)}`);
  }

  const label = artifact.kind === 'testcase'
    ? '下载 Excel'
    : artifact.kind === 'xmind'
      ? '下载 Markdown'
      : '下载 PDF';
  const icon = artifact.kind === 'testcase' ? 'grid_on' : artifact.kind === 'xmind' ? 'description' : 'picture_as_pdf';

  return (
    <>
      <div style={{ marginTop: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {artifact.kind === 'xmind' && (
          <button className="primary" onClick={downloadXmindFile} style={{ padding: '6px 12px', fontSize: 12 }}>
            <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>account_tree</span>
            下载 XMind
          </button>
        )}
        <button className="ghost" onClick={download} style={{ padding: '6px 12px', fontSize: 12 }}>
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>{icon}</span>
          {label}
        </button>
        <button className="ghost" onClick={openInLibrary} style={{ padding: '6px 12px', fontSize: 12 }}>
          <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>open_in_new</span>
          查看（AI 用例库）
        </button>
      </div>
      {exportDialog}
    </>
  );
}

function ArtifactSummaryCard({ summary }) {
  if (!summary) return null;
  const { kind, count, modules, file, xmindStats } = summary;
  const titleMap = {
    testcase: '已生成测试用例',
    xmind: '已生成 XMind 思维导图',
    req_analysis: '已生成需求分析报告',
  };
  const iconMap = {
    testcase: 'fact_check',
    xmind: 'account_tree',
    req_analysis: 'assignment',
  };
  const colorMap = {
    testcase: 'var(--c-primary)',
    xmind: 'var(--c-warn)',
    req_analysis: 'var(--c-bad-soft)',
  };
  return (
    <div style={{
      background: 'rgba(var(--c-primary-rgb),0.06)', border: '1px solid var(--c-border)',
      borderRadius: 12, padding: 14, marginBottom: 4,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <span className="mi" style={{ fontSize: 20, color: colorMap[kind] || 'var(--c-primary)' }}>{iconMap[kind] || 'description'}</span>
        <span style={{ fontSize: 14, fontWeight: 700, color: 'var(--c-text)' }}>{titleMap[kind] || '已生成结果'}</span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12.5, color: 'var(--c-text-3)' }}>
        {kind === 'testcase' && (
          <>
            <div><span className="muted">用例条数：</span><span style={{ color: 'var(--c-text)' }}>{count ?? 0}</span></div>
            {modules?.length > 0 && (
              <div>
                <span className="muted">覆盖模块：</span>
                <span style={{ color: 'var(--c-text)' }}>{modules.slice(0, 8).join('、')}{modules.length > 8 ? ` 等 ${modules.length} 个` : ''}</span>
              </div>
            )}
          </>
        )}
        {kind === 'xmind' && xmindStats && (
          <>
            {xmindStats.nodes != null && <div><span className="muted">节点数：</span><span style={{ color: 'var(--c-text)' }}>{xmindStats.nodes}</span></div>}
            {xmindStats.depth != null && <div><span className="muted">最大深度：</span><span style={{ color: 'var(--c-text)' }}>{xmindStats.depth}</span></div>}
          </>
        )}
        {file && (
          <div className="mono" style={{ fontSize: 11, color: 'var(--c-text-4)', wordBreak: 'break-all' }}>
            <span className="muted">保存位置：</span>{file}
          </div>
        )}
      </div>
    </div>
  );
}

function smartTitle(userText, aiText = '') {
  const src = (userText || '').trim();
  if (!src) return '新对话';
  // strip leading greetings / fillers
  const stripped = src
    .replace(/^(请|帮我|麻烦|你好|hi|hello)[，,、:：\s]*/i, '')
    .replace(/[?？！!。.\n\r]+$/, '')
    .trim() || src;
  // first meaningful segment
  const seg = stripped.split(/[。.!！?？\n；;]/)[0] || stripped;
  const title = seg.slice(0, 18).trim();
  return title || src.slice(0, 18);
}

// bug单#17：每条消息展示发送时间；AI 消息附耗时（<60s 显示秒，≥60s 显示「X分XX秒」）
function fmtMsgTime(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  if (isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function fmtDuration(ms) {
  if (!ms || ms <= 0) return '';
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return `${m}分${String(sec).padStart(2, '0')}秒`;
}

function CitationBlock({ sources }) {
  const [open, setOpen] = useState(false);
  if (!sources || sources.length === 0) return null;
  return (
    <div className="citations">
      <button className="ghost" onClick={() => setOpen(v => !v)} style={{ padding: '4px 10px', fontSize: 12 }}>
        <span className="mi" style={{ fontSize: 13, verticalAlign: -2, marginRight: 4 }}>
          {open ? 'expand_less' : 'expand_more'}
        </span>
        引用 {sources.length} 条
      </button>
      {open && (
        <ul>
          {sources.map((s, i) => (
            <li key={i}>
              <code className="mono">[{s.source} #{s.index}]</code>
              <span className="muted"> · score={Number(s.score).toFixed(3)}</span>
              {s.text && <div className="cite-text">{s.text}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ThinkingBlock({ text, streaming }) {
  const [open, setOpen] = useState(false);
  if (!text && !streaming) return null;

  const steps = text
    ? text.split(/\n(?=\d+[\.\、\)])/g)
        .filter(s => s.trim())
        .map(s => s.trim())
    : [];

  return (
    <details
      className="thinking-details"
      open={open || streaming}
      onToggle={(e) => setOpen(e.target.open)}
    >
      <summary className="thinking-summary">
        <span className="mi thinking-chevron">chevron_right</span>
        {streaming && <span className="thinking-pulse" />}
        {!streaming && <span className="thinking-dot" />}
        <span className="thinking-label">深度思考过程</span>
        {streaming && <span className="thinking-time">进行中…</span>}
      </summary>
      <div className="thinking-body-v2">
        {steps.length <= 1
          ? <p>{text || '正在思考…'}</p>
          : steps.map((s, i) => <p key={i}>{s}</p>)
        }
      </div>
    </details>
  );
}

const CHAT_MODE_GROUPS = [
  { key: 'qa', label: '问答' },
  { key: 'chat', label: '普通问答' },
  { key: 'testcase', label: '生成测试用例' },
  { key: 'xmind', label: '生成 XMind' },
  { key: 'req_analysis', label: '需求分析' },
  { key: 'augment', label: '信息补充' },
  { key: 'case_review', label: '用例评审' },  // bug单#12
];

const CHAT_MODE_KEYS = new Set(CHAT_MODE_GROUPS.map(g => g.key));

// bug单#30：文件引用下拉推广——各模式展示哪些组（case_review 为 #12验收③ 原有三组）。
// 下拉选择一律可选不必选：注入为参考资料，不选行为不变。
const FILE_PICKER_GROUPS = {
  docs: { key: 'docs', label: '需求文档', icon: 'description', color: 'var(--c-info)' },
  xmind: { key: 'xmind', label: 'XMind', icon: 'account_tree', color: 'var(--c-warn)' },
  cases: { key: 'cases', label: '测试用例', icon: 'fact_check', color: 'var(--c-primary)' },
};
const PICKER_MODES = {
  case_review: ['docs', 'xmind', 'cases'],
  testcase: ['docs', 'xmind', 'cases'],
  xmind: ['docs', 'xmind'],
  req_analysis: ['docs'],
};

function normalizeChatMode(mode) {
  return CHAT_MODE_KEYS.has(mode) ? mode : 'qa';
}

// 会话列表排序键：以「最后一条消息的发送时间」为准。
// 这样点击某个会话不会改变顺序，只有真正产生新消息才会把它排到最前。
// 兼容旧数据：早期消息没有 ts 字段时，从后往前找最近一条带时间戳的消息；
// 整条会话都没有时间戳时，回退到 updatedAt / createdAt（与历史排序行为一致）。
function chatSortKey(c) {
  const msgs = c?.messages || [];
  for (let i = msgs.length - 1; i >= 0; i--) {
    const ts = msgs[i]?.ts;
    if (typeof ts === 'number' && ts > 0) return ts;
  }
  return c?.updatedAt || c?.createdAt || 0;
}

// 会话列表展示的「最后消息时间」：今天显示 HH:MM，更早显示 M/D（跨年显示年份）
function fmtChatLastTime(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  if (isNaN(d.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear()
    && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return hm;
  if (d.getFullYear() !== now.getFullYear()) {
    return `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`;
  }
  return `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function groupChatsByMode(chats) {
  const groups = Object.fromEntries(CHAT_MODE_GROUPS.map(g => [g.key, []]));
  chats.forEach(c => {
    groups[normalizeChatMode(c.mode)].push({ ...c, mode: normalizeChatMode(c.mode) });
  });
  return CHAT_MODE_GROUPS
    .map(g => ({
      ...g,
      items: groups[g.key].sort(
        (a, b) => (chatSortKey(b) - chatSortKey(a))
      ),
    }));
}

function filenameFromPath(path) {
  if (!path) return '';
  return String(path).split(/[\\/]/).pop();
}

function summaryFromResult(result) {
  if (!result?.mode) return null;
  const file = result.output_file || result.pdf_file || '';
  if (result.mode === 'testcase') {
    const cases = result.data?.cases || [];
    const modules = Array.from(new Set(cases.map(c => c.module || c.sub_item || '').filter(Boolean)));
    return { kind: 'testcase', count: cases.length, modules, file };
  }
  if (result.mode === 'xmind') {
    const md = result.markdown || '';
    const lines = md.split('\n').filter(l => /^\s*[-*#]/.test(l));
    const depth = md.split('\n').reduce((mx, l) => {
      const m = l.match(/^(#+)\s/);
      return m ? Math.max(mx, m[1].length) : mx;
    }, 0);
    return { kind: 'xmind', file, xmindStats: { nodes: lines.length, depth: depth || null } };
  }
  if (result.mode === 'req_analysis') {
    return { kind: 'req_analysis', file: result.pdf_file || file };
  }
  return null;
}

function artifactFromResult(result) {
  if (!result?.mode) return null;
  if (result.mode === 'testcase') {
    const filename = filenameFromPath(result.output_file) || result.output_filename;
    return filename ? { kind: 'testcase', filename, outputFile: result.output_file } : null;
  }
  if (result.mode === 'xmind') {
    const filename = filenameFromPath(result.output_file) || result.output_filename;
    return filename ? { kind: 'xmind', filename, outputFile: result.output_file } : null;
  }
  if (result.mode === 'req_analysis') {
    const pdfFilename = result.pdf_filename || filenameFromPath(result.pdf_file);
    return pdfFilename ? {
      kind: 'req_analysis',
      filename: pdfFilename,
      pdfFilename,
      outputFile: result.output_file,
      pdfFile: result.pdf_file,
    } : null;
  }
  return null;
}

function buildChatHistory(messages = []) {
  return messages
    .filter(m => ['user', 'assistant'].includes(m.role))
    .filter(m => !m._streaming)
    .map(m => {
      let content = String(m.content || '').trim();
      if (content.startsWith('__REQ_ANALYSIS__')) {
        content = '[需求分析结果已生成]';
      }
      return { role: m.role, content };
    })
    .filter(m => m.content)
    .slice(-12);
}

export default function Chat({ workbenchMode, visible = true, onBusyChange }) {
  const [project] = useProject();
  const location = useLocation();
  const requestedMode = ['testcase', 'req_analysis', 'xmind'].includes(location.state?.chatMode) ? location.state.chatMode : null;
  const appliedMode = useRef(null);
  const [llm, selectedModel, setSelectedModel, defaultModel] = useScopedLLM('chat');
  const [chats, activeId, chatsApi] = useChats(project);
  const [, setLast] = useLast(project);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { onBusyChange?.(busy); }, [busy, onBusyChange]);
  const [selectedMode, setSelectedMode] = useState(requestedMode || 'qa');
  // AI 分模块开关：仅在 testcase / xmind 模式下生效；默认关闭 → 走单次直生成
  const [aiSplitEnabled, setAiSplitEnabled] = useState(() => {
    try { return localStorage.getItem('casemind.aiSplit') === '1'; } catch { return false; }
  });
  useEffect(() => {
    try { localStorage.setItem('casemind.aiSplit', aiSplitEnabled ? '1' : '0'); } catch {}
  }, [aiSplitEnabled]);
  // 需求大纲开关（bug单#9.1，仅 xmind；需开启 AI 分模块）：默认开启
  const [reqOutlineEnabled, setReqOutlineEnabled] = useState(() => {
    try { return localStorage.getItem('casemind.reqOutline') !== '0'; } catch { return true; }
  });
  useEffect(() => {
    try { localStorage.setItem('casemind.reqOutline', reqOutlineEnabled ? '1' : '0'); } catch {}
  }, [reqOutlineEnabled]);
  // 模块评审开关（bug单#9.1/9.2，testcase+xmind；需开启 AI 分模块）：默认开启
  const [unitReviewEnabled, setUnitReviewEnabled] = useState(() => {
    try { return localStorage.getItem('casemind.unitReview') !== '0'; } catch { return true; }
  });
  useEffect(() => {
    try { localStorage.setItem('casemind.unitReview', unitReviewEnabled ? '1' : '0'); } catch {}
  }, [unitReviewEnabled]);
  const streamCtrlRef = useRef(null);
  const scrollRef = useRef(null);
  const followLatest = useRef(true);
  const historyToggle = useRef(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const textareaRef = useRef(null);
  const [error, setError] = useState(null);
  const [lastAnalysis, setLastAnalysis] = useState(null);  // 最近一次需求分析数据

  // 图片上传相关状态
  const [selectedImages, setSelectedImages] = useState([]); // [{id, file, previewUrl}]
  const [viewerImage, setViewerImage] = useState(null);     // {urls: [], index: 0} | null
  const [isDragOver, setIsDragOver] = useState(false);
  const fileInputRef = useRef(null);

  // @-mention multitiling data: legacy cases + legacy xmind + requirement docs + output items
  const [legacyCases, setLegacyCases] = useState([]);
  const [legacyXMind, setLegacyXMind] = useState([]);
  const [docFiles, setDocFiles] = useState([]);
  const [outputItems, setOutputItems] = useState([]);
  const [mentionState, setMentionState] = useState(null); // { query, start } | null

  // bug单#12验收③ + #30：聊天框上方的文件引用下拉（各模式按 PICKER_MODES 出组）
  const [filePicks, setFilePicks] = useState({ docs: [], xmind: [], cases: [] });
  const [pickerMenuOpen, setPickerMenuOpen] = useState(null); // 组 key | null

  useEffect(() => {
    if (!visible) return;
    if (!project) {
      setLegacyCases([]);
      setLegacyXMind([]);
      setDocFiles([]);
      setOutputItems([]);
      return;
    }
    api.legacyListCases(project)
      .then(r => setLegacyCases(r.files || []))
      .catch(e => {
        console.error('Failed to load legacy cases:', e);
        setLegacyCases([]);
      });
    api.legacyListXMind(project)
      .then(r => setLegacyXMind(r.files || []))
      .catch(e => {
        console.error('Failed to load legacy xmind:', e);
        setLegacyXMind([]);
      });
    api.listFolders(project)
      .then(r => {
        const folders = r.folders || [];
        return Promise.all(
          folders.map(f => api.listFolderFiles(project, f.path).catch(() => ({ files: [] })))
        );
      })
      .then(results => {
        const allFiles = results.flatMap(r => r.files || []);
        setDocFiles(allFiles);
      })
      .catch(e => {
        console.error('Failed to load doc files:', e);
        setDocFiles([]);
      });
    api.listOutputs(project)
      .then(r => setOutputItems(r.outputs || []))
      .catch(e => {
        console.error('Failed to load outputs:', e);
        setOutputItems([]);
      });
  }, [project, visible]);

  const mentionCandidates = useMemo(() => {
    if (!mentionState) return [];
    const q = (mentionState.query || '').toLowerCase();

    const filterAndSlice = (items, labelKey, nameKey, sizeKey) => {
      const pool = items.map(item => ({
        label: String(item[labelKey] || ''),
        name: String(item[nameKey] || ''),
        ext: item.ext || (item.kind === 'xmind' ? '.md' : '.json'),
        size: item[sizeKey],
      }));
      if (!q) return pool.slice(0, 4);
      return pool.filter(r => r.label.toLowerCase().includes(q)).slice(0, 4);
    };

    // Legacy cases / xmind use file `name` (without extension) as @label.
    const stripExt = s => String(s || '').replace(/\.[^.]+$/, '');
    const lcPool = legacyCases.map(it => ({
      label: stripExt(it.name), name: it.name, ext: it.ext || '.xlsx',
      size: it.size, file_id: it.file_id,
    }));
    const xmPool = legacyXMind.map(it => ({
      label: stripExt(it.name), name: it.name, ext: it.ext || '.xmind',
      size: it.size, file_id: it.file_id,
    }));
    const lcFiltered = (q ? lcPool.filter(r => r.label.toLowerCase().includes(q)) : lcPool).slice(0, 4)
      .map(r => ({ ...r, category: 'legacy_case', catLabel: '历史用例' }));
    const xmFiltered = (q ? xmPool.filter(r => r.label.toLowerCase().includes(q)) : xmPool).slice(0, 4)
      .map(r => ({ ...r, category: 'legacy_xmind', catLabel: '历史 XMind' }));
    const reqDocs = filterAndSlice(docFiles, 'name', 'abs_path', 'size').map(r => ({ ...r, category: 'doc', catLabel: '需求文档' }));
    const tcOutputs = filterAndSlice(
      outputItems.filter(o => o.kind === 'testcase'), 'name', 'name', 'size'
    ).map(r => ({ ...r, category: 'out_tc', catLabel: '输出-测试用例' }));
    const xmOutputs = filterAndSlice(
      outputItems.filter(o => o.kind === 'xmind'), 'name', 'name', 'size'
    ).map(r => ({ ...r, category: 'out_xm', catLabel: '输出-XMind' }));

    return [...lcFiltered, ...xmFiltered, ...reqDocs, ...tcOutputs, ...xmOutputs];
  }, [legacyCases, legacyXMind, docFiles, outputItems, mentionState]);

  // bug单#12验收③/#30：下拉候选（与 @ 引用同一批数据源），mention 结构与后端一致
  const filePickerSources = useMemo(() => ({
    docs: docFiles.map(f => ({
      key: `doc:${f.abs_path || f.name}`,
      label: f.name,
      mention: { type: 'doc', path: f.abs_path, name: f.name },
    })),
    xmind: [
      ...legacyXMind.map(it => ({
        key: `lx:${it.file_id}`, label: it.name,
        mention: { type: 'legacy_xmind', file_id: it.file_id, name: it.name },
      })),
      ...outputItems.filter(o => o.kind === 'xmind').map(o => ({
        key: `ox:${o.name}`, label: o.name,
        mention: { type: 'output', kind: 'xmind', filename: o.name },
      })),
    ],
    cases: [
      ...legacyCases.map(it => ({
        key: `lc:${it.file_id}`, label: it.name,
        mention: { type: 'legacy_case', file_id: it.file_id, name: it.name },
      })),
      ...outputItems.filter(o => o.kind === 'testcase').map(o => ({
        key: `ot:${o.name}`, label: o.name,
        mention: { type: 'output', kind: 'testcase', filename: o.name },
      })),
    ],
  }), [docFiles, legacyXMind, legacyCases, outputItems]);

  // 切换对话时清空下拉选择与展开状态
  useEffect(() => {
    setFilePicks({ docs: [], xmind: [], cases: [] });
    setPickerMenuOpen(null);
  }, [activeId, workbenchMode]);

  function toggleFilePick(group, item) {
    setFilePicks(prev => {
      const cur = prev[group] || [];
      const exists = cur.some(m => JSON.stringify(m) === JSON.stringify(item.mention));
      return {
        ...prev,
        [group]: exists
          ? cur.filter(m => JSON.stringify(m) !== JSON.stringify(item.mention))
          : [...cur, item.mention],
      };
    });
  }

  function handleInputChange(e) {
    const v = e.target.value;
    setInput(v);
    const cursor = e.target.selectionStart ?? v.length;
    // find last '@' before cursor (any position, not just after whitespace)
    let at = -1;
    for (let i = cursor - 1; i >= 0; i--) {
      const ch = v[i];
      if (ch === '@') {
        at = i;
        break;
      }
      // stop if we hit whitespace (the @ is part of a previous word)
      if (/\s/.test(ch)) break;
    }
    if (at >= 0) {
      const q = v.slice(at + 1, cursor);
      // only show suggestions if the text after @ doesn't contain spaces or another @
      if (/^[^\s@]*$/.test(q)) {
        setMentionState({ query: q, start: at });
        return;
      }
    }
    setMentionState(null);
  }

  function insertMention(label) {
    if (!mentionState || !textareaRef.current) return;
    const v = input;
    const end = (textareaRef.current.selectionStart ?? v.length);
    const before = v.slice(0, mentionState.start);
    const after = v.slice(end);
    const next = `${before}@${label} ${after}`;
    setInput(next);
    setMentionState(null);
    setTimeout(() => {
      if (textareaRef.current) {
        const pos = before.length + label.length + 2;
        textareaRef.current.focus();
        textareaRef.current.setSelectionRange(pos, pos);
      }
    }, 0);
  }

  function extractMentions(text) {
    if (!text) return [];
    const stripExt = s => String(s || '').replace(/\.[^.]+$/, '');
    const lcLabels = new Map(legacyCases.map(it => [
      stripExt(it.name).toLowerCase(),
      { type: 'legacy_case', file_id: it.file_id, name: it.name },
    ]));
    const xmLabels = new Map(legacyXMind.map(it => [
      stripExt(it.name).toLowerCase(),
      { type: 'legacy_xmind', file_id: it.file_id, name: it.name },
    ]));
    const docLabels = new Map(docFiles.map(f => {
      const base = f.name.replace(/\.[^.]+$/, '');
      return [base.toLowerCase(), { type: 'doc', path: f.abs_path, name: f.name }];
    }));
    const outputLabels = new Map(outputItems.map(o => {
      const base = o.name.replace(/\.[^.]+$/, '');
      return [base.toLowerCase(), { type: 'output', kind: o.kind, filename: o.name }];
    }));

    const allLabels = new Map([...lcLabels, ...xmLabels, ...docLabels, ...outputLabels]);
    const found = [];
    const seen = new Set();

    const re = /(?:^|\s)@([^\s@]+)/g;
    let m;
    while ((m = re.exec(text)) !== null) {
      const tok = m[1].toLowerCase();
      if (seen.has(tok)) continue;
      if (allLabels.has(tok)) {
        seen.add(tok);
        found.push(allLabels.get(tok));
        continue;
      }
      const cand = [...allLabels.keys()].filter(k => k.startsWith(tok));
      if (cand.length === 1) {
        seen.add(cand[0]);
        found.push(allLabels.get(cand[0]));
      }
    }
    return found;
  }

  function dedupeMentions(list) {
    const seen = new Set();
    const out = [];
    for (const m of list || []) {
      const k = JSON.stringify(m);
      if (!seen.has(k)) { seen.add(k); out.push(m); }
    }
    return out;
  }

  const emptySession = useMemo(() => workbenchMode ? newChat(workbenchMode) : null, [project, workbenchMode]);
  const active = useMemo(
    () => {
      try {
        if (workbenchMode) {
          const group = chats.filter(chat => normalizeChatMode(chat.mode) === workbenchMode);
          return group.find(chat => chat.id === activeId)
            || group.sort((a, b) => chatSortKey(b) - chatSortKey(a))[0] || emptySession;
        }
        if (!activeId) return null;
        return chats.find(c => c.id === activeId) || null;
      } catch (e) {
        console.error('Error finding active chat:', e);
        setError('加载对话时出错：' + e.message);
        return null;
      }
    },
    [chats, activeId, workbenchMode, emptySession],
  );
  const mode = normalizeChatMode(active?.mode || selectedMode);

  useEffect(() => {
    if (workbenchMode || !chatsApi.ready) return;
    if (project && requestedMode && appliedMode.current !== location.key) {
      appliedMode.current = location.key;
      selectMode(requestedMode);
      return;
    }
    if (project && chats.length === 0) {
      const c = newChat('qa');
      chatsApi.save([c]);
      chatsApi.setActive(c.id);
      setSelectedMode('qa');
    } else if (project && !active && chats.length > 0) {
      const existing = [...chats]
        .filter(c => normalizeChatMode(c.mode) === selectedMode)
        .sort((a, b) => (chatSortKey(b) - chatSortKey(a)));
      const next = existing[0] || [...chats].sort((a, b) => (chatSortKey(b) - chatSortKey(a)))[0];
      if (next) {
        setSelectedMode(normalizeChatMode(next.mode));
        chatsApi.setActive(next.id);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, chats.length, activeId, chatsApi.ready, requestedMode, location.key]);

  // 同步批次的最新状态（含生成中的——SSE 静默断开时可自愈）
  const lastSyncedBatchRef = useRef({});  // { [batchId]: timestamp }
  async function syncCompletedBatches() {
    if (!project || !active) return;
    const msg = active.messages.find(m => m.batchManifest);
    if (!msg?.batchManifest) return;

    const batchId = msg.batchManifest.batch_id;
    const now = Date.now();
    const lastSync = lastSyncedBatchRef.current[batchId] || 0;

    // 如果最近 5 秒内已经同步过，跳过以避免频繁请求
    if (now - lastSync < 5000) return;

    try {
      // 从后端重新获取最新的 manifest
      const latestManifest = await api.batchGet(project, batchId);
      const patch = { batchManifest: latestManifest };
      // 前端还在等 SSE，但后端已是终态 → SSE 静默断开，自动恢复
      if (msg._batchRunning && latestManifest.status && latestManifest.status !== 'running') {
        patch._batchRunning = false;
        patch._currentUnitId = null;
        setBusy(false);
      } else if (msg._batchRunning && latestManifest.status === 'running'
        && !batchStreamCtrlRef.current[batchId]) {
        // 本标签页没有该批次的活跃连接（如页面刷新后恢复）而 manifest 仍为
        // running → 生成已中断（bug单#19）：停止转圈，卡片提供「继续生成」
        patch._batchRunning = false;
        patch._batchInterrupted = true;
        patch._currentUnitId = null;
        setBusy(false);
      }
      mutateMsgByPredicate(active.id, m => m._batchKey === msg._batchKey, patch);
      // 记录同步时间
      lastSyncedBatchRef.current[batchId] = now;
    } catch (e) {
      console.warn('Failed to sync batch manifest:', e);
    }
  }

  useEffect(() => {
    if (active) setSelectedMode(normalizeChatMode(active.mode));
  }, [active?.id, active?.mode]);

  // 当切换到有已完成批次的对话时，同步最新状态
  useEffect(() => {
    if (visible) syncCompletedBatches();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active?.id, project, visible]);

  // 批次运行期间定期兜底同步（5s 节流在 sync 内部）：
  // 即使 SSE 被代理/超时静默切断，进度也能从后端恢复
  const syncRef = useRef(null);
  useEffect(() => { syncRef.current = syncCompletedBatches; });
  useEffect(() => {
    if (!visible) return;
    const t = setInterval(() => { try { syncRef.current?.(); } catch { /* ignore */ } }, 5000);
    return () => clearInterval(t);
  }, [active?.id, project, visible]);

  useEffect(() => {
    followLatest.current = true;
  }, [active?.id]);

  useEffect(() => {
    if (scrollRef.current && followLatest.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [active?.id, active?.messages?.length, busy]);

  // 流式模式下内容持续更新，需要更频繁的自动滚动
  useEffect(() => {
    if (!busy) return;
    const lastMsg = active?.messages?.[active.messages.length - 1];
    if (!lastMsg?._streaming) return;
    const timer = setInterval(() => {
      if (scrollRef.current && followLatest.current) {
        scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      }
    }, 100);
    return () => clearInterval(timer);
  }, [busy, active?.messages]);

  function createNew() {
    const c = newChat(workbenchMode || selectedMode);
    chatsApi.save([c, ...chats]);
    chatsApi.setActive(c.id);
  }

  // ---- batch flow message mutator + handlers --------------------------
  const batchStreamCtrlRef = useRef({});  // { [batchId]: controller }
  const [batchPreview, setBatchPreview] = useState(null);  // {name, content, kind}
  // 导出命名弹窗（bug单#3）：需求分析 PDF 下载前确认文件名
  const [requestExportName, exportDialog] = useExportNameDialog();

  // ---- 任务中心登记（bug单#22）----------------------------------------
  // 单次生成/需求分析/评审/批次前置步骤等非批量任务：本地登记进 taskCenter，
  // 同时把 id 作为 task_id 传给后端（服务端登记同一 id），浮窗轮询合并时按 id 去重。
  const streamTaskIdRef = useRef(null);  // 当前流式任务 id（手动停止时标记中断）

  const trackTask = (kind, label, question, extra = {}) => {
    const id = `ui_${kind}_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    upsertTask({ id, kind, label, project, question, status: 'running', ...extra });
    return id;
  };
  const trackEnd = (id, status, message = '') =>
    updateTask(id, { status, current: null, message });

  function mutateMsgByPredicate(chatId, predicate, patch) {
    const raw = localStorage.getItem(`casemind.chats.${project}`) || '[]';
    let arr;
    try { arr = JSON.parse(raw); } catch { return; }
    const next = arr.map(c => {
      if (c.id !== chatId) return c;
      const msgs = c.messages.map(m => predicate(m) ? { ...m, ...patch } : m);
      return { ...c, messages: msgs, updatedAt: Date.now() };
    });
    localStorage.setItem(`casemind.chats.${project}`, JSON.stringify(next));
    window.dispatchEvent(new Event('casemind:chats'));
  }

  function readMsg(chatId, predicate) {
    const arr = JSON.parse(localStorage.getItem(`casemind.chats.${project}`) || '[]');
    const chat = arr.find(c => c.id === chatId);
    return chat?.messages.find(predicate) || null;
  }

  function patchManifestUnit(chatId, draftMsgKey, unitId, patch, extra = {}) {
    const cur = readMsg(chatId, m => m._batchKey === draftMsgKey);
    if (!cur?.batchManifest) return;
    const mf = {
      ...cur.batchManifest,
      units: cur.batchManifest.units.map(u => u.unit_id === unitId ? { ...u, ...patch } : u),
    };
    mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, { batchManifest: mf, ...extra });
  }

  async function handleBatchConfirm(chatId, draftMsgKey, units, opts) {
    const msg = readMsg(chatId, m => m._batchKey === draftMsgKey);
    if (!msg?.batchDraft) return;
    const draft = msg.batchDraft;
    const { question, kind, llmSnapshot, mentions, images } = draft;
    // 模块评审阶段（bug单#9.1/9.2）：勾选评审且未完成时，第一次确认先跑 AI 评审
    const reviewWanted = !!draft.reviewWanted && !msg._reviewDone;
    setBusy(true);
    if (reviewWanted) {
      // 保存用户编辑后的模块，再请求评审
      mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
        batchDraft: { ...draft, units },
        _reviewRunning: true,
      });
      let reviewTid = '';
      try {
        reviewTid = trackTask('review_units', '模块评审', question);
        const r = await api.batchReviewUnits(project, question, kind, units, llmSnapshot, {
          mentions: mentions || null,
          outline: draft.outline || '',
          taskId: reviewTid,
        });
        trackEnd(reviewTid, 'done', '模块评审完成');
        mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
          _reviewRunning: false,
          batchReview: r.review || { summary: '', overall_ok: true, issues: [] },
        });
      } catch (e) {
        trackEnd(reviewTid, 'failed', e.message || String(e));
        mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
          _reviewRunning: false,
          _reviewError: '模块评审失败：' + (e.message || String(e)),
        });
      }
      setBusy(false);
      return;
    }
    try {
      const r = await api.batchStart(project, question, kind, units, llmSnapshot, {
        mentions: mentions || null,
        images: images || null,
        max_parallel: opts?.max_parallel || 1,
        outline: draft.outline || '',
        review: (msg.batchReview || msg._reviewNotes)
          ? { ...(msg.batchReview || {}), user_notes: msg._reviewNotes || '' }
          : null,
      });
      const manifest = r.manifest;
      mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
        batchDraft: null,
        batchManifest: manifest,
        _batchRunning: true,
      });
      runBatchStream(chatId, draftMsgKey, manifest, llmSnapshot);
    } catch (e) {
      mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
        _batchError: e.message || String(e),
      });
      setBusy(false);
    }
  }

  function handleBatchCancel(chatId, draftMsgKey) {
    mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
      batchDraft: null,
      _batchCancelled: true,
    });
  }

  /** 启动批次生成 SSE 流（handleBatchConfirm / 中断重试共用，bug单#19）。
   *  任务进度同步注册到任务中心，浮窗跨页面显示。 */
  function runBatchStream(chatId, draftMsgKey, manifest, llmSnapshot) {
    const taskId = `batch:${manifest.batch_id}`;
    let tDone = 0, tFailed = 0;
    upsertBatchTask({
      id: taskId,
      batchId: manifest.batch_id,
      batchName: manifest.batch_name,
      kind: manifest.kind,
      project,
      question: manifest.question,
      total: manifest.units.length,
      status: 'running',
    });

    const ctrl = api.batchRunStream(project, manifest.batch_id, llmSnapshot, {
      target_cases_per_unit: 50, only_pending: true,
    }, {
      async onEvent(evt) {
        if (evt.event === 'unit_started') {
          setBatchProgress(taskId, { currentUnit: evt.name || evt.unit_id });
          patchManifestUnit(chatId, draftMsgKey, evt.unit_id, { status: 'running' },
            { _currentUnitId: evt.unit_id });
        } else if (evt.event === 'unit_done') {
          // 事件顶层字段即补丁（后端 unit_done/unit_failed 不带嵌套 unit 对象）
          tDone += 1;
          setBatchProgress(taskId, { done: tDone, failed: tFailed, currentUnit: null });
          patchManifestUnit(chatId, draftMsgKey, evt.unit_id, {
            status: evt.status || 'done',
            output_file: evt.output_file || null,
            case_count: evt.case_count || 0,
            node_count: evt.node_count || 0,
            error: null,
          }, { _currentUnitId: null });
        } else if (evt.event === 'unit_failed') {
          tFailed += 1;
          setBatchProgress(taskId, { done: tDone, failed: tFailed, currentUnit: null });
          patchManifestUnit(chatId, draftMsgKey, evt.unit_id, {
            status: evt.status || 'failed',
            error: evt.error || '未知错误',
          }, { _currentUnitId: null });
        } else if (evt.event === 'batch_done') {
          finishTask(taskId, tFailed > 0 ? 'partial' : 'done');
          // 从后端重新获取最新的 manifest 以确保状态一致
          try {
            const latestManifest = await api.batchGet(project, manifest.batch_id);
            mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
              _batchRunning: false,
              _batchInterrupted: false,
              _currentUnitId: null,
              batchManifest: latestManifest,
            });
          } catch (e) {
            console.warn('Failed to fetch final manifest:', e);
            // 降级：使用事件中的 manifest
            mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
              _batchRunning: false,
              _batchInterrupted: false,
              _currentUnitId: null,
            });
            if (evt.manifest) {
              mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
                batchManifest: evt.manifest,
              });
            }
          }
          setBusy(false);
          delete batchStreamCtrlRef.current[manifest.batch_id];
          api.listOutputs(project).then(r => setOutputItems(r.outputs || [])).catch(() => {});
        }
      },
      onError(err) {
        finishTask(taskId, 'failed');
        mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
          _batchError: err.message || String(err), _batchRunning: false,
        });
        setBusy(false);
        delete batchStreamCtrlRef.current[manifest.batch_id];
      },
    });
    batchStreamCtrlRef.current[manifest.batch_id] = ctrl;
  }

  /** 中断/失败批次继续生成（bug单#19）：only_pending 重跑 running/failed/pending 单元 */
  async function handleBatchRetry(chatId, draftMsgKey, manifest) {
    const msg = readMsg(chatId, m => m._batchKey === draftMsgKey);
    const llmSnapshot = msg?._batchCtx?.llmSnapshot;
    if (!llmSnapshot) {
      alert('缺少生成时的模型配置，无法继续生成。请重新发起生成。');
      return;
    }
    setBusy(true);
    mutateMsgByPredicate(chatId, m => m._batchKey === draftMsgKey, {
      _batchRunning: true, _batchError: null, _batchInterrupted: false,
    });
    runBatchStream(chatId, draftMsgKey, manifest, llmSnapshot);
  }

  // 确认需求大纲 → 携带大纲继续分模块（bug单#9.1）
  async function handleOutlineConfirm(chatId, key, outlineText) {
    const msg = readMsg(chatId, m => m._batchKey === key);
    if (!msg?._batchCtx) return;
    const { question, kind, llmSnapshot, mentions, images } = msg._batchCtx;
    setBusy(true);
    mutateMsgByPredicate(chatId, m => m._batchKey === key, {
      reqOutline: outlineText, _outlineDone: true, _batchSplitting: true,
    });
    let splitTid = '';
    try {
      splitTid = trackTask('split', 'AI 拆分模块', question);
      const draft = await api.batchSplit(project, question, kind, llmSnapshot, {
        mentions: mentions || null,
        images: images || null,
        target_cases_per_unit: 50,
        outline: outlineText,
      });
      trackEnd(splitTid, 'done', '模块拆分完成，待人工确认');
      mutateMsgByPredicate(chatId, m => m._batchKey === key, {
        _batchSplitting: false,
        batchDraft: {
          question, kind,
          units: draft.units || [],
          rationale: draft.rationale || '',
          fallback: !!draft.fallback,
          llmSnapshot, mentions: mentions || null, images: images || null,
          outline: outlineText,
          reviewWanted: unitReviewEnabled,
        },
      });
    } catch (e) {
      trackEnd(splitTid, 'failed', e.message || String(e));
      mutateMsgByPredicate(chatId, m => m._batchKey === key, {
        _batchSplitting: false, _batchError: e.message || String(e),
      });
    }
    setBusy(false);
  }

  // 取消需求大纲：整个批次流程终止
  function handleOutlineCancel(chatId, key) {
    mutateMsgByPredicate(chatId, m => m._batchKey === key, {
      reqOutline: null, _outlineDone: false, _batchCancelled: true,
    });
  }

  // 确认评审意见 → 按意见重新优化模块，返回新草稿（bug单#9）
  async function handleReviewConfirm(chatId, key, reviewText) {
    const msg = readMsg(chatId, m => m._batchKey === key);
    if (!msg?.batchDraft) return;
    const { question, kind, llmSnapshot, mentions, units } = msg.batchDraft;
    setBusy(true);
    mutateMsgByPredicate(chatId, m => m._batchKey === key, {
      _optimizing: true, _reviewNotes: reviewText, _reviewError: null,
    });
    let optTid = '';
    try {
      optTid = trackTask('optimize_units', '重新优化模块', question);
      const draft = await api.batchOptimizeUnits(project, question, kind, units, llmSnapshot, {
        mentions: mentions || null,
        outline: msg.batchDraft.outline || '',
        review: reviewText,
        target_cases_per_unit: 50,
        taskId: optTid,
      });
      trackEnd(optTid, 'done', '模块已重新优化，待人工确认');
      mutateMsgByPredicate(chatId, m => m._batchKey === key, {
        _optimizing: false, _reviewDone: true, batchReview: null,
        batchDraft: {
          ...msg.batchDraft,
          units: draft.units || msg.batchDraft.units,
          rationale: draft.rationale || msg.batchDraft.rationale,
          fallback: !!draft.fallback,
          optimized: true,
        },
      });
    } catch (e) {
      trackEnd(optTid, 'failed', e.message || String(e));
      mutateMsgByPredicate(chatId, m => m._batchKey === key, {
        _optimizing: false,
        _reviewError: '重新优化失败：' + (e.message || String(e)),
      });
    }
    setBusy(false);
  }

  // 跳过评审优化，直接用当前模块生成
  function handleReviewSkip(chatId, key) {
    mutateMsgByPredicate(chatId, m => m._batchKey === key, {
      _reviewDone: true, batchReview: null,
    });
  }

  // 取消模块评审 → 回到模块确认卡
  function handleReviewCancel(chatId, key) {
    mutateMsgByPredicate(chatId, m => m._batchKey === key, {
      batchReview: null, _reviewError: null,
    });
  }

  // 用例评审：按用户确认/编辑后的条目生成优化用例（bug单#12）
  async function handleCaseReviewApply(chatId, rvKey, items) {
    const msg = readMsg(chatId, m => m._caseReviewKey === rvKey);
    if (!msg?.caseReview) return;
    setBusy(true);
    mutateMsgByPredicate(chatId, m => m._caseReviewKey === rvKey, { _caseReviewApplying: true });
    let applyTid = '';
    try {
      applyTid = trackTask('case_review_apply', '生成优化/补充用例', msg.caseReview?.summary || '');
      const r = await api.caseReviewApply(project, items, msg._llmSnapshot, { title: '用例评审优化', taskId: applyTid });
      trackEnd(applyTid, 'done', `已生成 ${r.case_count ?? items.length} 条用例`);
      mutateMsgByPredicate(chatId, m => m._caseReviewKey === rvKey, {
        _caseReviewApplying: false,
        caseReviewResult: { output_file: r.output_file, case_count: r.case_count },
        artifact: { kind: 'testcase', filename: r.output_file, outputFile: r.output_file },
      });
      api.listOutputs(project)
        .then(rs => setOutputItems(rs.outputs || []))
        .catch(() => {});
      setLast({ kind: 'testcase', payload: { mode: 'testcase', output_file: r.output_file, data: { cases: r.cases } }, savedAt: Date.now() });
    } catch (e) {
      trackEnd(applyTid, 'failed', e.message || String(e));
      mutateMsgByPredicate(chatId, m => m._caseReviewKey === rvKey, {
        _caseReviewApplying: false,
        _caseReviewError: e.message || String(e),
      });
    }
    setBusy(false);
  }

  // 批次下载（bug单#3验收：合并文件与 zip 均需先弹命名框；fmt=xmind 为 bug单#15）
  function handleBatchDownload(manifest, fmt) {
    const fname = fmt === 'zip'
      ? `${manifest.batch_name}.zip`
      : fmt === 'xmind'
        ? `${manifest.batch_name}.xmind`
        : (manifest.kind === 'testcase' ? `${manifest.batch_name}.xlsx` : `${manifest.batch_name}.md`);
    requestExportName(fname, async (name) => {
      try {
        await api.batchDownload(project, manifest.batch_id, fmt, name);
      } catch (e) {
        alert('下载失败：' + (e.message || e));
      }
    });
  }

  async function handleBatchPreviewUnit(manifest, unit) {
    try {
      const r = await api.batchGetUnit(project, manifest.batch_id, unit.unit_id);
      if (r.missing) {
        alert('该模块文件尚未生成或已被删除。');
        return;
      }
      setBatchPreview({
        name: unit.output_file || `${unit.unit_id}.txt`,
        content: r.content || '',
        kind: manifest.kind,
      });
    } catch (e) {
      alert('查看失败：' + (e.message || e));
    }
  }

  function removeChat(id) {
    if (!confirm('删除此对话？')) return;
    const target = chats.find(c => c.id === id);
    const targetMode = normalizeChatMode(target?.mode || selectedMode);
    const next = chats.filter(c => c.id !== id);
    if (id === activeId) {
      const sameMode = [...next]
        .filter(c => normalizeChatMode(c.mode) === targetMode)
        .sort((a, b) => (chatSortKey(b) - chatSortKey(a)));
      if (sameMode.length > 0) {
        chatsApi.save(next);
        setSelectedMode(targetMode);
        chatsApi.setActive(sameMode[0].id);
      } else {
        const c = newChat(targetMode);
        chatsApi.save([c, ...next]);
        setSelectedMode(targetMode);
        chatsApi.setActive(c.id);
      }
    } else {
      chatsApi.save(next);
    }
  }

  function renameChat(id) {
    const target = chats.find(c => c.id === id);
    if (!target) return;
    const name = prompt('重命名对话', target.title || '新对话');
    if (name == null) return;
    chatsApi.save(chats.map(c => c.id === id ? { ...c, title: name.trim() || c.title } : c));
  }

  function selectMode(m) {
    const nextMode = normalizeChatMode(m);
    setSelectedMode(nextMode);
    if (active && active.messages.length === 0 && normalizeChatMode(active.mode) === nextMode) return;
    const existing = chats
      .filter(c => normalizeChatMode(c.mode) === nextMode)
      .sort((a, b) => (chatSortKey(b) - chatSortKey(a)));
    if (existing.length > 0) {
      chatsApi.setActive(existing[0].id);
    } else {
      const c = newChat(nextMode);
      chatsApi.save([c, ...chats]);
      chatsApi.setActive(c.id);
    }
  }

  // ---- image handlers ----
  function validateAndAddFiles(files) {
    const valid = [];
    for (const f of files) {
      const ext = '.' + (f.name || '').split('.').pop()?.toLowerCase();
      if (!ALLOWED_EXTENSIONS.has(ext)) {
        alert(`不支持的图片格式: ${ext}。允许: PNG, JPG, JPEG, GIF, WebP`);
        continue;
      }
      if (f.size > MAX_IMAGE_SIZE_MB * 1024 * 1024) {
        alert(`图片 ${f.name} 大小 ${(f.size / 1024 / 1024).toFixed(1)} MB 超过 ${MAX_IMAGE_SIZE_MB} MB 限制`);
        continue;
      }
      const previewUrl = URL.createObjectURL(f);
      valid.push({
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        file: f,
        previewUrl,
      });
    }
    if (valid.length > 0) {
      setSelectedImages(prev => [...prev, ...valid]);
    }
  }

  function handleFileSelect(e) {
    const files = e.target.files;
    if (files && files.length > 0) {
      validateAndAddFiles(Array.from(files));
    }
    // reset input so same file can be re-selected
    if (fileInputRef.current) fileInputRef.current.value = '';
  }

  function removeImage(id) {
    setSelectedImages(prev => {
      const item = prev.find(p => p.id === id);
      if (item) URL.revokeObjectURL(item.previewUrl);
      return prev.filter(p => p.id !== id);
    });
  }

  function handleDragOver(e) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(true);
  }

  function handleDragLeave(e) {
    e.preventDefault();
    e.stopPropagation();
    // Only set false if leaving the container itself (not a child)
    if (e.currentTarget === e.target || !e.currentTarget.contains(e.relatedTarget)) {
      setIsDragOver(false);
    }
  }

  function handleDrop(e) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragOver(false);
    const dt = e.dataTransfer;
    if (dt && dt.files && dt.files.length > 0) {
      validateAndAddFiles(Array.from(dt.files).filter(f => f.type.startsWith('image/')));
    }
  }

  function handlePaste(e) {
    const items = e.clipboardData?.items;
    if (!items || items.length === 0) return;
    const imageFiles = [];
    for (const item of items) {
      if (item.type && item.type.startsWith('image/')) {
        const blob = item.getAsFile();
        if (blob) {
          // 生成一个合理的文件名
          const ext = item.type.split('/')[1] || 'png';
          const renamed = new File([blob], `clipboard_${Date.now()}.${ext}`, { type: item.type });
          imageFiles.push(renamed);
        }
      }
    }
    if (imageFiles.length > 0) {
      e.preventDefault(); // 阻止默认粘贴行为（避免粘贴图片的 base64）
      validateAndAddFiles(imageFiles);
    }
  }

  function openViewer(urls, index) {
    setViewerImage({ urls, index });
  }

  function closeViewer() {
    setViewerImage(null);
  }

  function viewerPrev() {
    setViewerImage(prev => {
      if (!prev) return prev;
      return { ...prev, index: (prev.index - 1 + prev.urls.length) % prev.urls.length };
    });
  }

  function viewerNext() {
    setViewerImage(prev => {
      if (!prev) return prev;
      return { ...prev, index: (prev.index + 1) % prev.urls.length };
    });
  }

  // ---- keyboard handler for viewer ----
  useEffect(() => {
    if (!viewerImage) return;
    function onKey(e) {
      if (e.key === 'Escape') closeViewer();
      if (e.key === 'ArrowLeft') viewerPrev();
      if (e.key === 'ArrowRight') viewerNext();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [viewerImage]);

  async function send() {
    if (busy || !chatsApi.ready) return;
    if (!project) { alert('请先选择项目'); return; }
    if (!active) { createNew(); return; }
    // bug单#12验收③：评审模式下输入可为空，但三个下拉不能全为空（且需能解析出评审对象）
    const picksCount = mode === 'case_review'
      ? filePicks.docs.length + filePicks.xmind.length + filePicks.cases.length
      : 0;
    if (!input.trim() && selectedImages.length === 0 && picksCount === 0) return;
    if (!llm.api_key) { alert('请先在「设置」填写 API Key'); return; }
    const q = input.trim();
    // bug单#30：文件下拉选择（各模式按 PICKER_MODES 出组）与 @ 引用合并去重；
    // 评审模式仍要求解析出评审对象（在写入用户消息前拦截），生成类模式不选行为不变。
    const pickMentions = (PICKER_MODES[mode] || []).flatMap(g => filePicks[g] || []);
    const mergedMentions = dedupeMentions([...extractMentions(q), ...pickMentions]);
    if (mode === 'case_review') {
      if (mergedMentions.length === 0) {
        alert('请先在聊天框上方选择 需求文档 / Xmind / 测试用例（可多选），或用 @ 引用要评审的用例文件。');
        return;
      }
      // 验收③：评审必须有评审对象——需求文档/Xmind 仅作参考资料，需至少选择一个测试用例
      const hasCase = mergedMentions.some(
        m => m.type === 'legacy_case' || (m.type === 'output' && m.kind === 'testcase'),
      );
      if (!hasCase) {
        alert('请再选择要评审的测试用例（历史用例或输出的测试用例）——需求文档与 Xmind 仅作为评审参考。');
        return;
      }
    }
    const imgs = [...selectedImages];
    setInput('');
    setSelectedImages([]);

    // 上传图片
    let imageUrls = [];
    if (imgs.length > 0) {
      try {
        const files = imgs.map(img => img.file);
        const uploadResult = await api.uploadImages(project, files);
        imageUrls = (uploadResult.images || []).map(r => r.url);
      } catch (e) {
        alert('图片上传失败：' + (e.message || e));
        // 恢复图片到预览列表
        setSelectedImages(imgs);
        return;
      }
      // 清理预览 URL
      imgs.forEach(img => URL.revokeObjectURL(img.previewUrl));
    }

    const content = q
      || (imageUrls.length > 0 ? '[图片]' : '')
      || (mode === 'case_review' ? '（开始用例评审）' : '');
    const history = buildChatHistory(active.messages);
    const msgUser = { role: 'user', content, ts: Date.now(), images: imageUrls.length > 0 ? imageUrls : undefined };
    const isFirstMsg = active.messages.length === 0;

    // 1) persist user message immediately, then work off the snapshot
    //    (avoid reading stale `chats` via closure in the later updateActive call)
    const sessions = active === emptySession ? [active, ...chats] : chats;
    const chatsAfterUser = sessions.map(c => c.id === active.id ? ({
      ...c,
      messages: [...c.messages, msgUser],
      title: isFirstMsg ? smartTitle(q) : c.title,
      updatedAt: Date.now(),
    }) : c);
    chatsApi.save(chatsAfterUser);
    if (workbenchMode && activeId !== active.id) chatsApi.setActive(active.id);
    setBusy(true);
    const sendStart = performance.now();

    const mentions = mergedMentions;
    const useStream = getStreamOutput();

    // 辅助函数：原地更新最后一条 AI 消息
    const updateLastMsg = (updater) => {
      const currentChats = JSON.parse(
        localStorage.getItem(`casemind.chats.${project}`) || '[]'
      );
      const updated = currentChats.map(c => {
        if (c.id !== active.id) return c;
        const msgs = [...c.messages];
        msgs[msgs.length - 1] = { ...msgs[msgs.length - 1], ...updater };
        return { ...c, messages: msgs, updatedAt: Date.now() };
      });
      localStorage.setItem(`casemind.chats.${project}`, JSON.stringify(updated));
      window.dispatchEvent(new Event('casemind:chats'));
    };

    // augment 模式不走流式
    if (mode === 'augment') {
      let msgAI;
      let augTid = '';
      try {
        let displayText;
        if (imageUrls.length > 0) {
          displayText = '信息补充模式暂不支持图片分析，图片已保存但未用于记忆融合。';
        } else {
          augTid = trackTask('augment', 'AI 引用补充', q);
          const r = await api.augmentMemory(project, q, llm, '', augTid);
          trackEnd(augTid, 'done', '补充信息已融合进系统记忆');
          displayText =
            `已将补充信息融合进系统记忆。\n` +
            `• 字符数：${r.info_chars}\n` +
            `• memory.md：${r.memory_md_path}\n\n` +
            `可在「记忆面板」查看合并后的索引。`;
        }
        msgAI = { role: 'assistant', content: displayText, ts: Date.now() };
      } catch (e) {
        trackEnd(augTid, 'failed', e.message || String(e));
        msgAI = { role: 'assistant', content: '错误：' + (e.message || e), ts: Date.now() };
      }
      const chatsAfterAI = chatsAfterUser.map(c => c.id === active.id ? ({
        ...c, messages: [...c.messages, msgAI], updatedAt: Date.now(),
      }) : c);
      chatsApi.save(chatsAfterAI);
      setBusy(false);
      return;
    }

    // 批量生成模式（testcase / xmind）— 先 AI 拆分 → 用户确认 → 串行/并发生成
    // 仅当用户勾选「AI 分模块」开关时启用；否则走下面的直生成（流式或非流式）
    if ((mode === 'testcase' || mode === 'xmind') && aiSplitEnabled) {
      const batchKey = `batch_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      // bug单#9.1：xmind 且勾选「需求分析」时，AI 先出需求大纲，人工确认后再分模块
      const wantOutline = mode === 'xmind' && reqOutlineEnabled;
      const batchCtx = {
        question: q, kind: mode, llmSnapshot: llm,
        mentions: mentions || null, images: imageUrls.length > 0 ? imageUrls : null,
      };
      const placeholderMsg = {
        role: 'assistant', content: '', ts: Date.now(), _batchKey: batchKey,
        _batchCtx: batchCtx,
        ...(wantOutline ? { _outlinePending: true } : { _batchSplitting: true }),
      };
      const chatsWithPlaceholder = chatsAfterUser.map(c => c.id === active.id ? ({
        ...c, messages: [...c.messages, placeholderMsg], updatedAt: Date.now(),
      }) : c);
      chatsApi.save(chatsWithPlaceholder);

      if (!wantOutline) {
        let splitTid = '';
        try {
          splitTid = trackTask('split', 'AI 拆分模块', q);
          const draft = await api.batchSplit(project, q, mode, llm, {
            mentions: mentions || null,
            images: imageUrls.length > 0 ? imageUrls : null,
            target_cases_per_unit: 50,
          });
          trackEnd(splitTid, 'done', '模块拆分完成，待人工确认');
          mutateMsgByPredicate(active.id, m => m._batchKey === batchKey, {
            _batchSplitting: false,
            batchDraft: {
              question: q,
              kind: mode,
              units: draft.units || [],
              rationale: draft.rationale || '',
              fallback: !!draft.fallback,
              llmSnapshot: llm,
              mentions: mentions || null,
              images: imageUrls.length > 0 ? imageUrls : null,
              outline: '',
              reviewWanted: unitReviewEnabled,
            },
          });
          // title fallback if first message
          if (isFirstMsg) {
            const arr = JSON.parse(localStorage.getItem(`casemind.chats.${project}`) || '[]');
            const updated = arr.map(c => c.id === active.id ? ({
              ...c, title: smartTitle(q),
            }) : c);
            localStorage.setItem(`casemind.chats.${project}`, JSON.stringify(updated));
            window.dispatchEvent(new Event('casemind:chats'));
          }
        } catch (e) {
          trackEnd(splitTid, 'failed', e.message || String(e));
          mutateMsgByPredicate(active.id, m => m._batchKey === batchKey, {
            _batchSplitting: false, _batchError: e.message || String(e),
          });
        }
        setBusy(false);
        return;
      }

      // 需要大纲：AI 出大纲 → 停在确认卡（handleOutlineConfirm 接续分模块）
      let outlineTid = '';
      try {
        outlineTid = trackTask('req_outline', '生成需求大纲', q);
        const r = await api.batchReqOutline(project, q, mode, llm, {
          mentions: mentions || null,
          images: imageUrls.length > 0 ? imageUrls : null,
          taskId: outlineTid,
        });
        trackEnd(outlineTid, 'done', '需求大纲已生成，待人工确认');
        mutateMsgByPredicate(active.id, m => m._batchKey === batchKey, {
          _outlinePending: false,
          reqOutline: r.outline || '',
        });
      } catch (e) {
        trackEnd(outlineTid, 'failed', e.message || String(e));
        mutateMsgByPredicate(active.id, m => m._batchKey === batchKey, {
          _outlinePending: false, _outlineError: e.message || String(e),
        });
      }
      setBusy(false);
      return;
    }

    // 用例评审模式（bug单#12）：@引用/下拉选择用例 → AI 逐条评审 → 用户确认 → 仅生成优化/补充用例
    if (mode === 'case_review') {
      const rvKey = `crv_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const placeholderMsg = {
        role: 'assistant', content: '', ts: Date.now(), _caseReviewKey: rvKey,
        _caseReviewRunning: true, _llmSnapshot: llm,
      };
      chatsApi.save(chatsAfterUser.map(c => c.id === active.id ? ({
        ...c, messages: [...c.messages, placeholderMsg], updatedAt: Date.now(),
      }) : c));
      let crTid = '';
      try {
        crTid = trackTask('case_review', '用例评审', q);
        const r = await api.caseReviewAnalyze(project, q, llm, { mentions: mergedMentions, taskId: crTid });
        trackEnd(crTid, 'done',
          `评审完成，发现 ${(r.problems || []).length} 个问题`);
        mutateMsgByPredicate(active.id, m => m._caseReviewKey === rvKey, {
          _caseReviewRunning: false,
          caseReview: {
            summary: r.summary || '',
            problems: r.problems || [],
            sources: r.sources || [],
            case_count: r.case_count || 0,
            chunk_count: r.chunk_count || 1,
            failed_chunks: r.failed_chunks || 0,
          },
        });
      } catch (e) {
        trackEnd(crTid, 'failed', e.message || String(e));
        mutateMsgByPredicate(active.id, m => m._caseReviewKey === rvKey, {
          _caseReviewRunning: false, _caseReviewError: e.message || String(e),
        });
      }
      setBusy(false);
      return;
    }

    // 流式模式
    if (useStream) {
      // 插入占位 AI 消息
      const placeholderMsg = {
        role: 'assistant', content: '', ts: Date.now(), thinking: '',
        sources: [], elapsedMs: 0, _streaming: true,
      };
      let chatsWithPlaceholder = chatsAfterUser.map(c => c.id === active.id ? ({
        ...c, messages: [...c.messages, placeholderMsg], updatedAt: Date.now(),
      }) : c);
      chatsApi.save(chatsWithPlaceholder);

      let streamThinking = '';
      let streamAnswer = '';
      let streamNotices = [];  // bug单#29：图片识别模型自动切换提示

      // 任务中心登记（bug单#22）：qa/chat 等短任务也显示，完成/失败/停止都会更新卡片
      const streamTid = trackTask(mode, CHAT_MODE_LABELS[mode] || mode, q);
      streamTaskIdRef.current = streamTid;

      const controller = api.queryStream(
        project, q, mode, llm, null, history, mentions,
        imageUrls.length > 0 ? imageUrls : null,
        {
          onThinking(text) {
            streamThinking += text;
            updateLastMsg({ content: streamAnswer, thinking: streamThinking, _streaming: true });
          },
          onAnswer(text) {
            streamAnswer += text;
            updateLastMsg({ content: streamAnswer, thinking: streamThinking, _streaming: true });
          },
          onNotice(text) {
            streamNotices = [...streamNotices, text];
            updateLastMsg({ content: streamAnswer, thinking: streamThinking, notices: streamNotices, _streaming: true });
          },
          onDone(result) {
            const elapsedMs = Math.round(performance.now() - sendStart);
            const artifact = artifactFromResult(result);
            const summary = summaryFromResult(result);
            const isArtifactMode = mode === 'testcase' || mode === 'xmind';
            const finalContent = mode === 'req_analysis' && result?.data
              ? `__REQ_ANALYSIS__${JSON.stringify(result.data)}`
              : isArtifactMode
                ? ''
                : (streamAnswer || result?.answer || '');
            const notices = streamNotices.length ? streamNotices : (result?.llm_notices || []);
            updateLastMsg({
              content: finalContent,
              thinking: streamThinking,
              sources: result?.sources || [],
              artifact,
              summary,
              elapsedMs,
              ...(notices.length ? { notices } : {}),
              _streaming: false,
            });

            // 更新侧边栏最近结果
            if (mode === 'req_analysis' && result?.data) {
              setLast({ kind: 'req_analysis', payload: result, savedAt: Date.now() });
              setLastAnalysis(result.data);
            } else if (mode === 'testcase' && result?.data) {
              setLast({ kind: 'testcase', payload: result, savedAt: Date.now() });
            } else if (mode === 'xmind' && result?.output_file) {
              setLast({ kind: 'xmind', payload: result, savedAt: Date.now() });
            }

            setBusy(false);
            streamCtrlRef.current = null;
            trackEnd(streamTid, 'done',
              mode === 'req_analysis' ? '需求分析完成' : '生成完成');
            streamTaskIdRef.current = null;
          },
          onError(err) {
            updateLastMsg({
              content: '错误：' + (err.message || String(err)),
              thinking: streamThinking,
              ...(streamNotices.length ? { notices: streamNotices } : {}),
              _streaming: false,
            });
            setBusy(false);
            streamCtrlRef.current = null;
            trackEnd(streamTid, 'failed', err.message || String(err));
            streamTaskIdRef.current = null;
          },
        },
        streamTid
      );
      streamCtrlRef.current = controller;
      return;
    }

    // 非流式模式
    let msgAI;
    let nsTid = '';
    try {
      let r, displayText = '', thinking = '', sources = [], artifact = null, summary = null;
      nsTid = trackTask(mode, CHAT_MODE_LABELS[mode] || mode, q);
      if (mode === 'req_analysis') {
        r = await api.query(project, q, mode, llm, null, history, mentions, imageUrls.length > 0 ? imageUrls : null, nsTid);
        const analysisData = r.data || {};
        setLastAnalysis(analysisData);
        displayText = `__REQ_ANALYSIS__${JSON.stringify(analysisData)}`;
        artifact = artifactFromResult(r);
        summary = summaryFromResult(r);
        setLast({ kind: 'req_analysis', payload: r, savedAt: Date.now() });
      } else {
        r = await api.query(project, q, mode, llm, null, history, mentions, imageUrls.length > 0 ? imageUrls : null, nsTid);
        sources = r.sources || [];
        artifact = artifactFromResult(r);
        summary = summaryFromResult(r);
        // 所有模式统一解析 thinking 标签
        const sp = splitThinking(r.answer || '');
        thinking = sp.thinking;
        const answerBody = sp.answer;

        if (r.mode === 'qa' || r.mode === 'chat') {
          displayText = answerBody;
        } else if (r.mode === 'testcase') {
          displayText = '';
          setLast({ kind: 'testcase', payload: r, savedAt: Date.now() });
        } else if (r.mode === 'xmind') {
          displayText = '';
          setLast({ kind: 'xmind', payload: r, savedAt: Date.now() });
        }
      }
      const elapsedMs = Math.round(performance.now() - sendStart);
      const nsNotices = (r?.llm_notices || []).length ? r.llm_notices : undefined;  // bug单#29
      msgAI = { role: 'assistant', content: displayText, sources, thinking, artifact, summary, elapsedMs, ...(nsNotices ? { notices: nsNotices } : {}), ts: Date.now() };
      trackEnd(nsTid, 'done',
        mode === 'req_analysis' ? '需求分析完成' : '生成完成');
    } catch (e) {
      trackEnd(nsTid, 'failed', e.message || String(e));
      msgAI = { role: 'assistant', content: '错误：' + (e.message || e), ts: Date.now() };
    }

    // append AI message onto the *post-user* snapshot, not the stale closure
    const chatsAfterAI = chatsAfterUser.map(c => c.id === active.id ? ({
      ...c,
      messages: [...c.messages, msgAI],
      title: isFirstMsg && msgAI.role === 'assistant' && !msgAI.content.startsWith('错误：')
        ? smartTitle(q, msgAI.content) : c.title,
      updatedAt: Date.now(),
    }) : c);
    chatsApi.save(chatsAfterAI);
    setBusy(false);
  }

  async function handleDownloadPDF(artifact = null, analysisData = null, exportName = null) {
    if (artifact?.pdfFilename || (artifact?.kind === 'req_analysis' && artifact?.filename)) {
      await api.downloadOutput(project, 'req_analysis', artifact.pdfFilename || artifact.filename, exportName || undefined);
      return;
    }
    const data = analysisData || lastAnalysis;
    if (!data || !project) {
      alert('暂无分析数据');
      return;
    }
    const result = await api.generateReqAnalysisReport(project, data);
    if (result.pdf_base64) {
      // 将 base64 转为 Blob 并触发下载
      const byteChars = atob(result.pdf_base64);
      const byteNums = new Array(byteChars.length);
      for (let i = 0; i < byteChars.length; i++) {
        byteNums[i] = byteChars.charCodeAt(i);
      }
      const byteArr = new Uint8Array(byteNums);
      const blob = new Blob([byteArr], { type: 'application/pdf' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = exportName || result.filename || `需求分析报告_${project}.pdf`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }
  }

  const chatGroups = groupChatsByMode(chats);
  const selectedGroup = chatGroups.find(g => g.key === mode) || chatGroups[0];
  const modeIcons = {
    qa: CircleHelp,
    chat: MessageSquare,
    testcase: ClipboardCheck,
    xmind: Network,
    req_analysis: FileSearch,
    augment: ListPlus,
    case_review: BookOpen,
  };

  const renderChatItem = c => (
    <div key={c.id} className={'chat-item' + (c.id === activeId ? ' active' : '')}>
      <button className="chat-item-title ui-title-button" type="button" aria-pressed={c.id === activeId}
        aria-label={c.title || '新对话'} title={c.title || '新对话'} onClick={() => {
          setSelectedMode(normalizeChatMode(c.mode));
          chatsApi.setActive(c.id);
          setHistoryOpen(false);
          if (historyToggle.current?.getClientRects().length) historyToggle.current.focus({ preventScroll: true });
        }}>
        <span>{c.title || '新对话'}</span>
        <span className="chat-item-meta"><span>{c.messages.length} 条消息</span><span>{fmtChatLastTime(chatSortKey(c))}</span></span>
      </button>
      <div className="chat-item-actions">
        <button type="button" className="icon-btn" onClick={() => renameChat(c.id)} title="重命名" aria-label={'重命名 ' + (c.title || '新对话')}>
          <span className="mi" aria-hidden="true">edit</span>
        </button>
        <button type="button" className="icon-btn" onClick={() => removeChat(c.id)} title="删除" aria-label={'删除 ' + (c.title || '新对话')}>
          <span className="mi" aria-hidden="true">close</span>
        </button>
      </div>
    </div>
  );
  return (
    <div className={workbenchMode ? 'chat-workspace' : 'chat-workspace chat-page'}>
      {!workbenchMode && <>
        <PageHeader title="AI 对话" subtitle="引用项目资料提问、分析需求或生成测试用例。"
          actions={<button className="btn-primary" type="button" onClick={createNew} disabled={!chatsApi.ready}><Plus size={17} aria-hidden="true" />新建对话</button>} />
        <SectionNav label="对话模式" value={mode} onChange={selectMode}
          sections={chatGroups.map(group => ({ id: group.key, label: group.label, icon: modeIcons[group.key] }))} />
        <button type="button" className="ui-button chat-history-toggle" ref={historyToggle} aria-expanded={historyOpen} aria-controls="chat-history" onClick={() => setHistoryOpen(open => !open)}>
          <History size={16} aria-hidden="true" />会话历史 <span>{selectedGroup.items.length}</span><ChevronDown size={15} aria-hidden="true" />
        </button>
      </>}
      <div className="chat-layout">
      {error && (
        <div className="card" style={{ borderColor: 'var(--c-bad-strong)', background: 'rgba(var(--c-bad-strong-rgb),0.1)', marginBottom: 16 }}>
          <p style={{ color: 'var(--c-bad-strong)', margin: 0 }}>
            <span className="mi" style={{ verticalAlign: -2, marginRight: 6 }}>error</span>
            {error}
          </p>
          <button className="ghost" onClick={() => setError(null)} style={{ marginTop: 8 }}>关闭</button>
        </div>
      )}
      {!workbenchMode && <aside id="chat-history" className="chat-list" data-open={historyOpen} aria-label="会话历史">
        <header className="chat-sidebar-heading"><History size={17} aria-hidden="true" /><h2>会话历史</h2><span>{selectedGroup.items.length}</span></header>
        <div className="chat-session-pane">
          {selectedGroup.items.length === 0 ? (
            <div className="chat-empty-state">
              <MessageSquare size={22} aria-hidden="true" />
              <p>此模式暂无会话</p>
            </div>
          ) : selectedGroup.items.map(renderChatItem)}
        </div>
      </aside>}

      <div className="chat-main ui-panel">
        {workbenchMode && <div className="knowledge-chat-sessions">
          <label className="knowledge-field">当前会话
            <select aria-label="选择会话" value={active?.id || ''} disabled={busy || !selectedGroup.items.length || !chatsApi.ready} onChange={e => chatsApi.setActive(e.target.value)}>
              {!selectedGroup.items.length && <option value={active?.id || ''}>新对话</option>}
              {selectedGroup.items.map(chat => <option key={chat.id} value={chat.id}>{chat.title || '新对话'}</option>)}
            </select>
          </label>
          <button className="ui-button" type="button" disabled={busy || !chatsApi.ready} onClick={createNew}>新建对话</button>
        </div>}
        {!workbenchMode && <PanelHeading title={active?.title || '新对话'} actions={<span className="ui-pill" data-tone="violet">{selectedGroup.label}</span>} />}
        {workbenchMode && <hr className="ui-divider" />}
        <div
          ref={scrollRef}
          onScroll={event => {
            if (workbenchMode) return;
            const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
            followLatest.current = scrollHeight - scrollTop - clientHeight < 32;
          }}
          hidden={Boolean(workbenchMode && !active?.messages.length && !busy)}
          className="chat-transcript"
          role={!workbenchMode ? 'region' : undefined}
          aria-label={!workbenchMode ? '对话消息' : undefined}
          tabIndex={!workbenchMode && active?.messages.length > 0 ? 0 : undefined}
          style={{
            display: 'flex', flexDirection: 'column', gap: 16,
            overflow: 'auto',
          }}
        >
          {(!active || active.messages.length === 0) && (
            <div className="chat-start">
              <Glyph icon={Sparkles} tone="violet" />
              <p>{project ? '输入内容，开始当前模式的对话。' : '请选择项目后开始对话。'}</p>
            </div>
          )}
          {active?.messages.map((m, i) => {
            const isReqAnalysis = typeof m.content === 'string' && m.content.startsWith('__REQ_ANALYSIS__');
            let analysisData = null;
            let displayContent = m.content;
            if (isReqAnalysis) {
              try {
                analysisData = JSON.parse(m.content.slice('__REQ_ANALYSIS__'.length));
                displayContent = '';
              } catch {}
            }
            const hasImages = m.images && m.images.length > 0;
            return (
            <div key={i} className={`bubble ${m.role === 'assistant' ? 'ai' : 'user'}`}>
              {!workbenchMode && m.role === 'assistant' && <div className="chat-message-author"><Sparkles size={15} aria-hidden="true" />AI 助手</div>}
              {m.role === 'assistant' && <ThinkingBlock text={m.thinking} streaming={m._streaming} />}
              {/* 用户消息中的图片 */}
              {hasImages && (
                <div className="message-images">
                  {m.images.map((url, idx) => (
                    <div
                      key={idx}
                      className="message-image-card"
                      onClick={() => openViewer(m.images, idx)}
                      title="点击查看大图"
                    >
                      <img src={url} alt={`图片 ${idx + 1}`} loading="lazy" />
                    </div>
                  ))}
                </div>
              )}
              {isReqAnalysis && analysisData ? (
                <ReqAnalysisCard
                  data={analysisData}
                  onDownloadPDF={() => new Promise(resolve => {
                    const def = m.artifact?.pdfFilename || `需求分析报告_${project}.pdf`;
                    // 确认后下载；取消时也要 resolve，否则卡片上的"生成中…"会卡住
                    requestExportName(def, async (name) => {
                      try { await handleDownloadPDF(m.artifact, analysisData, name); }
                      catch (e) { alert('PDF 下载失败：' + (e.message || e)); }
                      resolve();
                    }, resolve);
                  })}
                />
              ) : m._outlinePending ? (
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <span className="mi" style={{ color: 'var(--c-primary)', animation: 'pulse 1.4s infinite' }}>article</span>
                  <span className="muted">AI 正在分析需求，生成需求大纲…</span>
                </div>
              ) : m._outlineError && !m.reqOutline ? (
                <div className="err">需求大纲生成失败：{m._outlineError}</div>
              ) : m.reqOutline && !m._outlineDone ? (
                <ReqOutlineCard
                  outline={m.reqOutline}
                  disabled={busy}
                  onConfirm={(text) => handleOutlineConfirm(active.id, m._batchKey, text)}
                  onCancel={() => handleOutlineCancel(active.id, m._batchKey)}
                />
              ) : m._batchSplitting ? (
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <span className="mi" style={{ color: 'var(--c-primary)', animation: 'pulse 1.4s infinite' }}>auto_awesome</span>
                  <span className="muted">AI 正在拆分模块…</span>
                </div>
              ) : m._batchError && !m.batchDraft && !m.batchManifest ? (
                <div className="err">批量生成失败：{m._batchError}</div>
              ) : m._reviewRunning ? (
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <span className="mi" style={{ color: 'var(--c-warn)', animation: 'pulse 1.4s infinite' }}>rate_review</span>
                  <span className="muted">AI 正在评审模块拆分方案…</span>
                </div>
              ) : m._optimizing ? (
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <span className="mi" style={{ color: 'var(--c-primary)', animation: 'pulse 1.4s infinite' }}>auto_fix_high</span>
                  <span className="muted">正在按评审意见重新优化模块…</span>
                </div>
              ) : m.batchReview && !m._reviewDone ? (
                <>
                  {m._reviewError && (
                    <div className="err" style={{ marginBottom: 8 }}>{m._reviewError}</div>
                  )}
                  <UnitReviewCard
                    review={m.batchReview}
                    disabled={busy}
                    onConfirm={(text) => handleReviewConfirm(active.id, m._batchKey, text)}
                    onSkip={() => handleReviewSkip(active.id, m._batchKey)}
                    onCancel={() => handleReviewCancel(active.id, m._batchKey)}
                  />
                </>
              ) : m.batchDraft ? (
                <UnitDraftCard
                  key={m._reviewDone ? 'units-optimized' : 'units-draft'}
                  draft={m.batchDraft}
                  disabled={busy}
                  reviewMode={!!m.batchDraft.reviewWanted && !m._reviewDone}
                  optimized={!!m._reviewDone}
                  onConfirm={(units, opts) => handleBatchConfirm(active.id, m._batchKey, units, opts)}
                  onCancel={() => handleBatchCancel(active.id, m._batchKey)}
                />
              ) : m.batchManifest && m._batchRunning ? (
                <BatchProgressCard
                  batchName={m.batchManifest.batch_name}
                  kind={m.batchManifest.kind}
                  units={m.batchManifest.units}
                  currentUnitId={m._currentUnitId}
                  batchStatus="running"
                />
              ) : m.batchManifest ? (
                <BatchResultCard
                  manifest={m.batchManifest}
                  onDownload={(fmt) => handleBatchDownload(m.batchManifest, fmt)}
                  onPreviewUnit={(u) => handleBatchPreviewUnit(m.batchManifest, u)}
                  onRetry={() => handleBatchRetry(active.id, m._batchKey, m.batchManifest)}
                  interrupted={!!m._batchInterrupted}
                />
              ) : m._caseReviewRunning ? (
                <div className="row" style={{ gap: 8, alignItems: 'center' }}>
                  <span className="mi" style={{ color: 'var(--c-info)', animation: 'pulse 1.4s infinite' }}>fact_check</span>
                  <span className="muted">AI 正在逐条评审用例…</span>
                </div>
              ) : m._caseReviewError && !m.caseReview ? (
                <div className="err">用例评审失败：{m._caseReviewError}</div>
              ) : m.caseReview ? (
                <>
                  {m._caseReviewError && (
                    <div className="err" style={{ marginBottom: 8 }}>生成优化用例失败：{m._caseReviewError}</div>
                  )}
                  <CaseReviewCard
                    project={project}
                    data={m.caseReview}
                    result={m.caseReviewResult || null}
                    disabled={busy}
                    onConfirm={(items) => handleCaseReviewApply(active.id, m._caseReviewKey, items)}
                  />
                </>
              ) : m.summary && (m.summary.kind === 'testcase' || m.summary.kind === 'xmind') ? (
                <ArtifactSummaryCard summary={m.summary} />
              ) : (
                <div>{displayContent}</div>
              )}
              {!isReqAnalysis && !m.batchDraft && !m.batchManifest && !m.reqOutline && !m.batchReview
                && (!m.caseReview || m.caseReviewResult)
                && <ArtifactActions project={project} artifact={m.artifact} />}
              {m.role === 'assistant' && <CitationBlock sources={m.sources} />}
              {(m.ts || (m.role === 'assistant' && !m._streaming && m.elapsedMs > 0) || (m.notices || []).length > 0) && (
                <div className="msg-meta">
                  {(m.notices || []).length > 0 && (
                    <span style={{ color: 'var(--c-info)' }}>
                      {(m.notices || []).map((n, i) => (
                        <span key={i} style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                          {i > 0 && ' · '}
                          <span className="mi" style={{ fontSize: 12, verticalAlign: -2 }}>swap_horiz</span>
                          {n}
                        </span>
                      ))}
                      {m.ts || (m.role === 'assistant' && !m._streaming && m.elapsedMs > 0) ? ' · ' : ''}
                    </span>
                  )}
                  {m.ts ? fmtMsgTime(m.ts) : ''}
                  {m.role === 'assistant' && !m._streaming && m.elapsedMs > 0
                    ? `${m.ts ? ' · ' : ''}耗时 ${fmtDuration(m.elapsedMs)}` : ''}
                </div>
              )}
            </div>
            );
          })}
          {busy && (() => {
            const last = active?.messages?.[active.messages.length - 1];
            if (last?._streaming) return false;
            if (last?._batchSplitting || last?._batchRunning || last?.batchDraft || last?.batchManifest) return false;
            if (last?._outlinePending || last?._reviewRunning || last?._optimizing) return false;
            if (last?._caseReviewRunning || last?._caseReviewApplying) return false;
            if (last?.reqOutline && !last?._outlineDone) return false;
            if (last?.batchReview && !last?._reviewDone) return false;
            if (last?.caseReview && !last?.caseReviewResult) return false;
            return true;
          })() && (
            <div className="bubble ai" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <span className="mi" style={{ color: 'var(--c-primary)', animation: 'pulse 1.4s infinite' }}>auto_awesome</span>
              <span className="muted">{mode === 'req_analysis' ? '正在分析需求文档…' : mode === 'chat' ? '正在生成回答…' : '正在检索并生成回答…'}</span>
            </div>
          )}
        </div>

        <div
          className={`card image-upload-area chat-composer ${isDragOver ? 'drag-over' : ''}`}
          style={{ marginTop: 16, position: 'relative' }}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
        >
          {/* 隐藏的文件选择 input */}
          <input
            ref={fileInputRef}
            type="file"
            accept=".png,.jpg,.jpeg,.gif,.webp"
            multiple
            style={{ display: 'none' }}
            onChange={handleFileSelect}
          />
          {/* bug单#12验收③ + #30：聊天框上方的文件引用下拉（各模式按 PICKER_MODES 出组） */}
          {(PICKER_MODES[mode] || []).length > 0 && (
            <FilePickers
              groups={(PICKER_MODES[mode] || []).map(k => FILE_PICKER_GROUPS[k])}
              sources={filePickerSources}
              picks={filePicks}
              onToggle={toggleFilePick}
              onClearGroup={(g) => setFilePicks(prev => ({ ...prev, [g]: [] }))}
              openKey={pickerMenuOpen}
              onOpenChange={setPickerMenuOpen}
              busy={busy}
              hint={mode === 'case_review'
                ? '三类可任意组合（可多选/单选），至少选其一；输入框可留空。'
                : undefined}
            />
          )}
          {/* 图片预览列表 */}
          {selectedImages.length > 0 && (
            <div className="image-preview-list">
              {selectedImages.map((img) => (
                <div key={img.id} className="image-preview-item">
                  <img src={img.previewUrl} alt={img.file.name} />
                  <button
                    className="remove-btn"
                    onClick={() => removeImage(img.id)}
                    title="移除此图片"
                  >
                    <span className="mi" style={{ fontSize: 14 }}>close</span>
                  </button>
                </div>
              ))}
            </div>
          )}
          <textarea
            ref={textareaRef}
            aria-label="对话内容"
            value={input}
            onChange={handleInputChange}
            onSelect={handleInputChange}
            onPaste={handlePaste}
            placeholder={
              mode === 'augment'
                ? '输入要补充到项目记忆的需求、业务规则或决策记录…'
                : mode === 'req_analysis'
                ? '粘贴或输入需求文档内容（PRD、需求规格说明等），AI 将自动分析其中的矛盾、遗漏、逻辑漏洞和风险。也可使用 @ 引用已上传的需求文档。'
                : mode === 'chat'
                ? '输入消息。此模式不检索项目文档。'
                : mode === 'case_review'
                ? '在上方下拉选择 评审对象/参考资料（可多选，至少选其一）；此处可填写评审重点（可留空，填写时以你的输入为准）。AI 将逐条评审，确认后仅生成需要优化或补充的用例。'
                : '输入问题或描述要生成的内容。输入 @ 可引用文件。'
            }
            onKeyDown={e => {
              if (e.nativeEvent.isComposing || e.keyCode === 229) return;
              if (mentionState && mentionCandidates.length > 0) {
                if (e.key === 'Escape') { setMentionState(null); e.preventDefault(); return; }
                if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                  e.preventDefault();
                  insertMention(mentionCandidates[0].label);
                  return;
                }
              }
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          {mentionState && mentionCandidates.length > 0 && (
            <div style={{
              position: 'absolute', left: 20, bottom: 'calc(100% - 8px)',
              background: 'rgba(var(--c-card-rgb),0.95)',
              backdropFilter: 'blur(12px)',
              border: '1px solid rgba(var(--c-primary-rgb),0.3)',
              borderRadius: 12,
              padding: 6,
              minWidth: 300,
              maxHeight: 360,
              overflow: 'auto',
              boxShadow: '0 8px 32px rgba(var(--c-shadow-rgb),0.5)',
              zIndex: 20,
            }}>
              <div className="muted mono" style={{ padding: '4px 10px', fontSize: 10, letterSpacing: '0.14em', textTransform: 'uppercase' }}>
                引用文件 · 按 Tab/Enter 选中
              </div>
              {(() => {
                const categories = ['历史用例', '历史 XMind', '需求文档', '输出-测试用例', '输出-XMind'];
                let globalIdx = 0;
                return categories.map(cat => {
                  const items = mentionCandidates.filter(mc => mc.catLabel === cat);
                  if (items.length === 0) return null;
                  return (
                    <div key={cat}>
                      <div className="muted" style={{ padding: '6px 10px 2px', fontSize: 10, letterSpacing: '0.1em' }}>
                        {cat}
                      </div>
                      {items.map(c => {
                        const idx = globalIdx++;
                        const icon = c.category === 'legacy_case' ? 'table_chart'
                          : c.category === 'legacy_xmind' ? 'account_tree'
                          : c.category === 'doc' ? 'description'
                          : c.category === 'out_tc' ? 'fact_check' : 'account_tree';
                        const iconColor = c.category === 'legacy_case' ? 'var(--c-ok)'
                          : c.category === 'legacy_xmind' ? 'var(--c-warn)'
                          : c.category === 'doc' ? '#85c1e9'
                          : c.category === 'out_tc' ? 'var(--c-primary)' : 'var(--c-warn)';
                        return (
                          <div
                            key={`${c.category}:${c.name}`}
                            onClick={() => insertMention(c.label)}
                            style={{
                              padding: '8px 10px', borderRadius: 8, cursor: 'pointer',
                              background: idx === 0 ? 'rgba(var(--c-primary-deep-rgb),0.25)' : 'transparent',
                              display: 'flex', alignItems: 'center', gap: 8,
                            }}
                            onMouseEnter={e => e.currentTarget.style.background = 'rgba(var(--c-primary-deep-rgb),0.25)'}
                            onMouseLeave={e => e.currentTarget.style.background = idx === 0 ? 'rgba(var(--c-primary-deep-rgb),0.25)' : 'transparent'}
                          >
                            <span className="mi" style={{ fontSize: 16, color: iconColor }}>{icon}</span>
                            <span style={{ fontSize: 13, color: 'var(--c-text)' }}>@{c.label}</span>
                            <span className="mono muted" style={{ fontSize: 11, marginLeft: 'auto' }}>{c.ext}</span>
                          </div>
                        );
                      })}
                    </div>
                  );
                });
              })()}
            </div>
          )}
          <div className="row chat-composer-footer" style={{ marginTop: 10, justifyContent: 'space-between' }}>
            {workbenchMode ? <span className="muted">
              <span className="mi" style={{ fontSize: 14, verticalAlign: -2, marginRight: 4 }}>model_training</span>
              {llm.model || '未配置模型'}
            </span> : <span className="ui-note chat-key-hint">Enter 发送 · Shift + Enter 换行</span>}
            <div className="chat-composer-actions" style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
              <AiModelSelect
                value={selectedModel}
                onChange={setSelectedModel}
                defaultModel={defaultModel}
                disabled={busy}
                title="选择本次对话模型"
              />
              {(mode === 'testcase' || mode === 'xmind') && (
                <label
                  title="开启后：AI 先把需求拆成多个模块，确认后逐模块生成（适合大需求）；关闭：直接一次性生成（速度快、适合冒烟）"
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 6,
                    padding: '4px 10px', borderRadius: 8, fontSize: 12,
                    border: '1px solid var(--c-border)',
                    background: aiSplitEnabled ? 'rgba(var(--c-primary-rgb),0.14)' : 'transparent',
                    color: aiSplitEnabled ? 'var(--c-primary)' : 'var(--c-text-3)',
                    cursor: busy ? 'not-allowed' : 'pointer',
                    opacity: busy ? 0.6 : 1,
                    userSelect: 'none',
                  }}
                >
                  <input
                    type="checkbox"
                    checked={aiSplitEnabled}
                    disabled={busy}
                    onChange={e => setAiSplitEnabled(e.target.checked)}
                    style={{ accentColor: 'var(--c-primary)', margin: 0 }}
                  />
                  <span className="mi" style={{ fontSize: 14 }}>auto_awesome</span>
                  AI 分模块
                </label>
              )}
              {/* 需求大纲（bug单#9.1，仅 xmind，需开启 AI 分模块）：默认开启 */}
              {mode === 'xmind' && (
                <label
                  title="开启后：AI 先生成需求大纲，人工确认/编辑后再分模块，生成内容与大纲保持一致（bug单#9.1）。需开启「AI 分模块」"
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 6,
                    padding: '4px 10px', borderRadius: 8, fontSize: 12,
                    border: '1px solid var(--c-border)',
                    background: reqOutlineEnabled && aiSplitEnabled ? 'rgba(var(--c-info-rgb),0.14)' : 'transparent',
                    color: reqOutlineEnabled && aiSplitEnabled ? 'var(--c-info)' : 'var(--c-text-3)',
                    cursor: busy || !aiSplitEnabled ? 'not-allowed' : 'pointer',
                    opacity: busy || !aiSplitEnabled ? 0.5 : 1,
                    userSelect: 'none',
                  }}
                >
                  <input
                    type="checkbox"
                    checked={reqOutlineEnabled}
                    disabled={busy || !aiSplitEnabled}
                    onChange={e => setReqOutlineEnabled(e.target.checked)}
                    style={{ accentColor: 'var(--c-info)', margin: 0 }}
                  />
                  <span className="mi" style={{ fontSize: 14 }}>article</span>
                  需求分析
                </label>
              )}
              {/* 模块评审（bug单#9.1/9.2，需开启 AI 分模块）：默认开启 */}
              {(mode === 'testcase' || mode === 'xmind') && (
                <label
                  title="开启后：AI 分模块确认后先做模块评审，可补充意见，AI 按意见重新优化模块后再生成（bug单#9.1/9.2）。需开启「AI 分模块」"
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 6,
                    padding: '4px 10px', borderRadius: 8, fontSize: 12,
                    border: '1px solid var(--c-border)',
                    background: unitReviewEnabled && aiSplitEnabled ? 'rgba(var(--c-warn-rgb),0.14)' : 'transparent',
                    color: unitReviewEnabled && aiSplitEnabled ? 'var(--c-warn)' : 'var(--c-text-3)',
                    cursor: busy || !aiSplitEnabled ? 'not-allowed' : 'pointer',
                    opacity: busy || !aiSplitEnabled ? 0.5 : 1,
                    userSelect: 'none',
                  }}
                >
                  <input
                    type="checkbox"
                    checked={unitReviewEnabled}
                    disabled={busy || !aiSplitEnabled}
                    onChange={e => setUnitReviewEnabled(e.target.checked)}
                    style={{ accentColor: 'var(--c-warn)', margin: 0 }}
                  />
                  <span className="mi" style={{ fontSize: 14 }}>rate_review</span>
                  模块评审
                </label>
              )}
              <button
                className="upload-icon-btn"
                onClick={() => fileInputRef.current?.click()}
                title="上传图片 (支持拖拽和 Ctrl+V 粘贴)"
                disabled={busy}
              >
                <span className="mi" style={{ fontSize: 20 }}>image</span>
              </button>
              {busy ? (
                <button
                  className="primary"
                  onClick={() => {
                    streamCtrlRef.current?.abort();
                    streamCtrlRef.current = null;
                    // 任务中心：手动停止 → 标记中断（bug单#22）
                    if (streamTaskIdRef.current) {
                      trackEnd(streamTaskIdRef.current, 'interrupted', '已手动停止');
                      streamTaskIdRef.current = null;
                    }
                    // 清除占位消息的 _streaming 状态
                    const currentChats = JSON.parse(
                      localStorage.getItem(`casemind.chats.${project}`) || '[]'
                    );
                    const updated = currentChats.map(c => {
                      if (c.id !== active.id) return c;
                      const msgs = [...c.messages];
                      if (msgs.length > 0 && msgs[msgs.length - 1]._streaming) {
                        msgs[msgs.length - 1] = { ...msgs[msgs.length - 1], _streaming: false };
                      }
                      return { ...c, messages: msgs, updatedAt: Date.now() };
                    });
                    localStorage.setItem(`casemind.chats.${project}`, JSON.stringify(updated));
                    window.dispatchEvent(new Event('casemind:chats'));
                    setBusy(false);
                  }}
                  style={{ background: 'linear-gradient(135deg, var(--c-bad-soft), var(--c-bad-strong))' }}
                >
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>stop</span>
                  停止
                </button>
              ) : (
                <button className="primary" disabled={!chatsApi.ready || (!input.trim() && !selectedImages.length && mode !== 'case_review')} onClick={send}>
                  <span className="mi" style={{ fontSize: 16, verticalAlign: -3, marginRight: 4 }}>send</span>
                  发送
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
      </div>
      {/* 图片查看器 */}
      {viewerImage && (
        <div className="image-viewer-overlay" onClick={closeViewer}>
          <button className="image-viewer-close" onClick={closeViewer} title="关闭 (Esc)">
            <span className="mi">close</span>
          </button>
          {viewerImage.urls.length > 1 && (
            <>
              <button
                className="image-viewer-nav prev"
                onClick={(e) => { e.stopPropagation(); viewerPrev(); }}
                title="上一张 (←)"
              >
                <span className="mi">chevron_left</span>
              </button>
              <button
                className="image-viewer-nav next"
                onClick={(e) => { e.stopPropagation(); viewerNext(); }}
                title="下一张 (→)"
              >
                <span className="mi">chevron_right</span>
              </button>
            </>
          )}
          <img
            src={viewerImage.urls[viewerImage.index]}
            alt={`图片 ${viewerImage.index + 1}`}
            onClick={(e) => e.stopPropagation()}
          />
          {viewerImage.urls.length > 1 && (
            <div className="image-viewer-counter">
              {viewerImage.index + 1} / {viewerImage.urls.length}
            </div>
          )}
        </div>
      )}
      {/* 导出命名弹窗（需求分析 PDF 等） */}
      {exportDialog}
      {/* 批次单元预览 modal —— 与 AI 用例库 / 单次生成一致的格式（bug单#16 起支持在线编辑另存） */}
      {batchPreview && (
        <BatchUnitPreview
          project={project}
          name={batchPreview.name}
          kind={batchPreview.kind}
          content={batchPreview.content}
          onClose={() => setBatchPreview(null)}
        />
      )}
    </div>
  );
}

