import { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import { useTaskFeed } from '../useTaskFeed.js';
import { AiTaskCard, CARD_STYLE, ProgressBar, CardHeader } from './AiTaskCard.jsx';
import CompactTaskBadge from './CompactTaskBadge.jsx';

// 平台内缩略圆标/完整面板的视图偏好（bug单#22 验收：默认缩略，用户可切换并记住）
const VIEW_KEY = 'casemind.progressView';

/**
 * 任务中心浮窗（bug单#19/#22）
 * 统一展示所有后台任务进度，切到任何页面都持续可见，无需切回原页面查看。
 * 数据源：useTaskFeed = 本地 taskCenter 即时推送 + GET /api/tasks 2s 轮询合并，
 * 覆盖批量生成、单次生成、需求分析、用例评审、批次前置步骤、@引用补充，
 * 以及刷新后由服务端识别的中断批次；五阶段分析 / 记忆构建仍走专用 tracker 卡。
 */

const CONTAINER_STYLE = {
  position: 'fixed',
  top: 80,
  right: 20,
  width: 420,
  zIndex: 1000,
  display: 'flex',
  flexDirection: 'column',
  gap: 10,
  maxHeight: 'calc(100vh - 100px)',
  overflowY: 'auto',
};

export default function GlobalProgress({ project }) {
  const navigate = useNavigate();
  const [progress, setProgress] = useState(null);
  const [progressType, setProgressType] = useState(null); // 'legacy' 或 'memory'
  const [pollingInterval, setPollingInterval] = useState(null);

  // 统一任务流（bug单#22）：本地推送 + /api/tasks 轮询合并（含中断批次识别）
  const { tasks: feedTasks, dismiss, clearHistory } = useTaskFeed(project);

  // 一键清理历史任务（bug单#26）：后端清注册器 + 前端水位线隐藏已结束任务
  async function handleClearHistory() {
    try {
      await api.clearTasks();
    } catch (e) {
      alert(`清理历史任务失败：${e?.message || e}`);
      return;
    }
    clearHistory();
  }

  // 缩略/完整视图（bug单#22 验收）：默认缩略圆形浮标；新任务开始自动弹回缩略并显示。
  // hidden = 用户手动关闭浮标，直到下一个新任务出现再显示。
  const [view, setView] = useState(() => {
    try { return localStorage.getItem(VIEW_KEY) === 'full' ? 'full' : 'compact'; }
    catch { return 'compact'; }
  });
  const switchView = (v) => {
    setView(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* ignore */ }
  };
  const [hidden, setHidden] = useState(false);
  const seenIdsRef = useRef(new Set());
  useEffect(() => {
    const ids = new Set(feedTasks.map(t => t.id));
    const hasNewRunning = feedTasks.some(
      t => t.status === 'running' && !seenIdsRef.current.has(t.id),
    );
    seenIdsRef.current = ids;
    if (hasNewRunning) {
      setHidden(false);
      setView('compact');
    }
    if (feedTasks.length === 0) setHidden(false);
  }, [feedTasks]);

  // 如果没有项目，不显示
  if (!project) {
    return null;
  }

  // 检查是否有正在进行的任务
  useEffect(() => {
    if (!project) {
      console.log('[GlobalProgress] No project selected');
      return;
    }

    let mounted = true;

    const checkProgress = async () => {
      try {
        // 先检查五阶段分析进度
        const legacyProgress = await api.legacyAnalysisProgress(project);

        if (!mounted) return;

        if (['running', 'paused'].includes(legacyProgress.status)) {
          setProgress(legacyProgress);
          setProgressType('legacy');
          startPolling('legacy');
          return;
        }

        // 再检查AI记忆构建进度
        try {
          const memoryProgress = await api.getMemoryBuildProgress(project);

          if (!mounted) return;

          if (['running', 'paused'].includes(memoryProgress.status)) {
            setProgress(memoryProgress);
            setProgressType('memory');
            startPolling('memory');
          }
        } catch (err) {
          console.warn('[GlobalProgress] Memory progress check failed:', err.message);
        }
      } catch (err) {
        console.warn('[GlobalProgress] Legacy progress check failed:', err.message);
      }
    };

    checkProgress();

    return () => {
      mounted = false;
      stopPolling();
    };
  }, [project]);

  // 启动轮询
  function startPolling(type) {
    stopPolling();

    const interval = setInterval(async () => {
      try {
        let newProgress;
        if (type === 'legacy') {
          newProgress = await api.legacyAnalysisProgress(project);
        } else {
          newProgress = await api.getMemoryBuildProgress(project);
        }

        setProgress(newProgress);

        // 如果任务完成/取消/错误，停止轮询
        if (['completed', 'cancelled', 'error'].includes(newProgress.status)) {
          stopPolling();
          setTimeout(() => {
            setProgress(null);
            setProgressType(null);
          }, 3000); // 3秒后自动隐藏
        }
      } catch (e) {
        console.error('[GlobalProgress] Polling error:', e);
      }
    }, 2000);

    setPollingInterval(interval);
  }

  // 停止轮询
  function stopPolling() {
    if (pollingInterval) {
      clearInterval(pollingInterval);
      setPollingInterval(null);
    }
  }

  // 暂停任务
  async function handlePause() {
    try {
      if (progressType === 'legacy') {
        await api.legacyAnalysisPause(project);
      } else {
        await api.pauseMemoryBuild(project);
      }
    } catch (e) {
      console.error('[GlobalProgress] Pause error:', e);
    }
  }

  // 继续任务
  async function handleResume() {
    try {
      if (progressType === 'legacy') {
        await api.legacyAnalysisResume(project);
      } else {
        await api.resumeMemoryBuild(project);
      }
    } catch (e) {
      console.error('[GlobalProgress] Resume error:', e);
    }
  }

  // 取消任务
  async function handleCancel() {
    if (!confirm('确定要取消当前任务吗？')) return;

    try {
      if (progressType === 'legacy') {
        await api.legacyAnalysisCancel(project);
      } else {
        await api.cancelMemoryBuild(project);
      }

      stopPolling();
      setProgress(null);
      setProgressType(null);
    } catch (e) {
      console.error('[GlobalProgress] Cancel error:', e);
    }
  }

  // 格式化时间
  function formatSeconds(seconds) {
    if (!seconds && seconds !== 0) return '0:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, '0')}`;
  }

  // 五阶段/记忆构建由专用 tracker 卡渲染，通用列表中排除，避免重复
  const aiTasks = feedTasks.filter(t => t.kind !== 'legacy_analysis' && t.kind !== 'memory_build');

  if (!progress && aiTasks.length === 0) return null;

  const isLegacy = progressType === 'legacy';
  const title = isLegacy ? '五阶段分析' : '构建 AI 记忆';
  const icon = isLegacy ? 'analytics' : 'build';

  // 手动关闭后不显示，直到下一个新任务开始（见上方 effect）
  if (hidden) return null;

  // 缩略版（bug单#22 验收）：圆形浮标，按聚合状态变色，点击展开完整版
  if (view === 'compact') {
    return (
      <div style={{ position: 'fixed', top: 80, right: 20, zIndex: 1000 }}>
        <CompactTaskBadge
          tasks={aiTasks}
          tracker={progress ? {
            running: ['running', 'paused'].includes(progress.status),
            pct: progress.progress_percent || 0,
            label: title,
          } : null}
          onExpand={() => switchView('full')}
          onClose={() => setHidden(true)}
        />
      </div>
    );
  }

  return (
    <div style={CONTAINER_STYLE}>
      {/* 收起为缩略浮标（bug单#22 验收：支持用户切换缩略版/完整版）+ 一键清理（bug单#26） */}
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
        <button
          className="ghost"
          title="清理除进行中外的全部任务（批次历史记录不受影响）"
          disabled={aiTasks.filter((t) => t.status !== 'running' && t.status !== 'paused').length === 0}
          onClick={handleClearHistory}
          style={{ padding: '2px 10px', fontSize: 11 }}
        >
          <span className="mi" style={{ fontSize: 14 }}>delete_sweep</span>
          清理历史
        </button>
        <button
          className="ghost"
          title="收起为缩略浮标（点击浮标可再次展开）"
          onClick={() => switchView('compact')}
          style={{ padding: '2px 10px', fontSize: 11 }}
        >
          <span className="mi" style={{ fontSize: 14 }}>unfold_less</span>
          缩略
        </button>
      </div>
      {/* AI 任务（批量/单次/评审/前置步骤/中断，本地推送 + 轮询合并） */}
      {aiTasks.map(t => (
        <AiTaskCard
          key={t.id}
          task={t}
          onDismiss={() => dismiss(t.id)}
          onOpen={t.kind === 'atp_run' && t.id.startsWith('atp-run-')
            ? () => navigate('/atp/executions')
            : null}
        />
      ))}

      {/* 五阶段分析 / AI 记忆构建（原有卡片） */}
      {progress && (
        <div style={CARD_STYLE}>
          {/* 标题栏 + 控制按钮 */}
          <CardHeader
            icon={icon}
            iconColor="var(--c-primary)"
            spinning={progress.status === 'running'}
            title={title}
            statusLabel={progress.status === 'running' ? '运行中' : progress.status === 'paused' ? '已暂停' : (progress.message || '')}
            statusColor={progress.status === 'running' ? 'var(--c-ok)' : '#ffc107'}
            dismissible={false}
            actions={(
              <>
                {progress.status === 'running' && (
                  <button
                    className="ghost"
                    onClick={handlePause}
                    style={{ padding: '4px 8px', fontSize: 11 }}
                    title="暂停"
                  >
                    <span className="mi" style={{ fontSize: 14 }}>pause</span>
                  </button>
                )}
                {progress.status === 'paused' && (
                  <button
                    className="primary"
                    onClick={handleResume}
                    style={{ padding: '4px 8px', fontSize: 11 }}
                    title="继续"
                  >
                    <span className="mi" style={{ fontSize: 14 }}>play_arrow</span>
                  </button>
                )}
                <button
                  className="danger-ghost"
                  onClick={handleCancel}
                  style={{ padding: '4px 8px', fontSize: 11 }}
                  title="取消"
                >
                  <span className="mi" style={{ fontSize: 14 }}>close</span>
                </button>
              </>
            )}
          />

          {/* 当前消息 */}
          <div style={{ fontSize: 11, color: 'var(--c-text-4)', marginBottom: 10 }}>
            {progress.message || '处理中...'}
          </div>

          {/* 进度条 */}
          <ProgressBar
            percent={progress.progress_percent || 0}
            color={progress.status === 'paused'
              ? 'linear-gradient(90deg, var(--c-warn), #f0d87a)'
              : 'linear-gradient(90deg, var(--c-ok), var(--c-primary))'}
          />

          {/* 详细信息 */}
          <div style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, 1fr)',
            gap: 10,
            fontSize: 11,
          }}>
            {isLegacy ? (
              <>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>阶段</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {progress.current_stage}/{progress.total_stages}
                  </div>
                </div>
                {progress.total_batches > 0 && (
                  <div>
                    <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>批次</div>
                    <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                      {progress.completed_batches}/{progress.total_batches}
                    </div>
                  </div>
                )}
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>LLM调用</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-primary)' }}>
                    {progress.llm_calls}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>提取信号</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {progress.extracted_signals}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>耗时</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {formatSeconds(progress.elapsed_seconds)}
                  </div>
                </div>
              </>
            ) : (
              <>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>步骤</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {progress.current_step}/{progress.total_steps}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>文件</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {progress.processed_files}/{progress.total_files}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>LLM调用</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-primary)' }}>
                    {progress.llm_calls}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>知识点</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-ok)' }}>
                    {progress.extracted_kps}
                  </div>
                </div>
                <div>
                  <div style={{ color: 'var(--c-text-4)', marginBottom: 2 }}>耗时</div>
                  <div style={{ fontWeight: 600, color: 'var(--c-text)' }}>
                    {formatSeconds(progress.elapsed_seconds)}
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
