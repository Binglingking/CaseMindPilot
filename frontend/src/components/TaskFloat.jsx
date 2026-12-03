import { useEffect, useState } from 'react';
import { PictureInPicture2 } from 'lucide-react';
import {
  pipSupported, isFloatOpen, openFloat, closeFloat,
  onFloatStateChange, requestNotifyPermission, bindNotifier,
} from '../floatController.js';

/**
 * 顶栏「浮窗」按钮（bug单#22）。
 *
 * 画中画窗口的生命周期在 floatController.js：
 *   - 点击按钮手动开/关，打开即完整任务列表（默认 380×520，记住上次调整的尺寸）；
 *   - 任务开始不自动开窗（自动弹出仅保留在平台内圆形浮标上，bug单#22 验收③）。
 *
 * 兜底（内网 http / 旧浏览器）：画中画不可用时提示，转而申请系统通知权限，
 * 任务完成/失败时发 Windows 通知（应用内浮窗本来就常驻可见）。
 */
export default function TaskFloatButton() {
  const [open, setOpen] = useState(isFloatOpen());

  useEffect(() => onFloatStateChange(setOpen), []);

  async function handleClick() {
    if (isFloatOpen()) {
      closeFloat();
      return;
    }
    if (!pipSupported()) {
      // 兜底：内网 http 访问或旧浏览器 → 申请系统通知权限
      requestNotifyPermission();
      bindNotifier();
      alert('当前浏览器环境不支持画中画浮窗（需 Chrome/Edge 116+，且通过 https 或 localhost 访问）。\n'
        + '应用内右上角的任务缩略浮标仍可用，任务完成时会发系统通知。');
      return;
    }
    try {
      await openFloat();
    } catch {
      alert('打开画中画浮窗失败（浏览器可能拒绝了请求，请重试）。');
    }
  }

  return (
    <button
      className="ui-button aurora-float-button"
      aria-label="任务浮窗"
      aria-pressed={open}
      onClick={handleClick}
      title={open ? '关闭全局任务浮窗' : '打开全局任务浮窗（画中画，切到其他应用时悬浮显示进度）'}
    >
      <PictureInPicture2 size={16} aria-hidden="true" />
      <span>任务浮窗</span>
    </button>
  );
}
