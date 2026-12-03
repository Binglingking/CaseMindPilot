// 画中画全局任务浮窗内容（bug单#22）：完整任务卡列表（最初样式，全部项目），
// 独立 2s 轮询 /api/tasks；由 floatController.js 渲染进画中画窗口。
import { useTaskFeed } from '../useTaskFeed.js';
import { api } from '../api';
import { AiTaskCard } from './AiTaskCard.jsx';

const ENDED = new Set(['done', 'partial', 'failed', 'interrupted', 'cancelled']);

export default function FloatTaskList() {
  const { tasks, dismiss, clearHistory } = useTaskFeed(null);
  const finishedCount = tasks.filter((t) => ENDED.has(t.status)).length;

  // 一键清理历史任务（bug单#26）：后端清注册器 + 前端水位线隐藏已结束任务，
  // 进行中/暂停任务不受影响。显式报错不静默（沿用 bug单#21 口径）。
  const handleClear = async () => {
    try {
      await api.clearTasks();
    } catch (e) {
      alert(`清理历史任务失败：${e?.message || e}`);
      return;
    }
    clearHistory();
  };

  return (
    <div style={{
      padding: 12, display: 'flex', flexDirection: 'column', gap: 10,
      minHeight: '100%', boxSizing: 'border-box',
    }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 6,
        fontSize: 12, color: 'var(--c-text-4)', padding: '2px 4px',
      }}>
        <span className="mi" style={{ fontSize: 14 }}>picture_in_picture</span>
        任务浮窗 · 全部项目
        <span style={{ flex: 1 }} />
        <button
          className="ghost"
          disabled={finishedCount === 0}
          onClick={handleClear}
          title="清理除进行中外的全部任务（批次历史记录不受影响）"
          style={{ padding: '2px 8px', fontSize: 11 }}
        >
          <span className="mi" style={{ fontSize: 13 }}>delete_sweep</span>
          清理历史
        </button>
      </div>
      {tasks.length === 0 ? (
        <div style={{
          color: 'var(--c-text-4)', fontSize: 12, textAlign: 'center',
          padding: '48px 0',
        }}>
          当前没有 AI 任务
        </div>
      ) : tasks.map((t) => (
        <AiTaskCard key={t.id} task={t} onDismiss={() => dismiss(t.id)} />
      ))}
    </div>
  );
}
