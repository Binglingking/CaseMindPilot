"""报告展示辅助：名称修复与稳定的展示兜底。"""
from __future__ import annotations


_MOJIBAKE_MARKERS = ("�", "Ã", "Â", "æ", "ç", "å", "è", "é")


def repair_text(value: object, fallback: str = "") -> str:
    """尽力修复 UTF-8 被错误按 Latin-1 解码的文本。

    真正无法恢复的替换字符不继续展示，避免报告中心出现乱码；调用方提供稳定
    fallback（通常是执行 ID）保证报告仍然可识别。
    """
    text = str(value or "").strip()
    if not text:
        return fallback
    if "�" in text:
        return fallback or "未命名报告"
    if any(marker in text for marker in _MOJIBAKE_MARKERS):
        try:
            repaired = text.encode("latin1").decode("utf-8")
            if repaired and repaired != text and "�" not in repaired:
                return repaired
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return text


def report_name(run_id: str, raw_name: object = "") -> str:
    """报告中心统一展示名称：优先执行任务名，异常时回退稳定短 ID。"""
    short_id = (str(run_id or "").strip()[:12] or "unknown")
    return repair_text(raw_name, f"执行任务 {short_id}")
