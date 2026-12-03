"""中文字体查找 — fpdf2 生成中文 PDF 的共用辅助。

从 services/req_analysis_service.py 抽出共用（AITestPilot 报告同样需要中文 PDF，
修复清单#12）：按常见路径查找本机已装的中文字体，找不到返回 None——
调用方据此决定降级行为（不产出必乱码的 PDF）。
"""
from __future__ import annotations

from pathlib import Path


def find_chinese_font() -> str | None:
    """在常见路径查找中文字体文件，返回第一个存在的路径；找不到返回 None。"""
    candidates = [
        # Windows
        "C:/Windows/Fonts/msyh.ttc",       # 微软雅黑
        "C:/Windows/Fonts/msyhbd.ttc",     # 微软雅黑粗体
        "C:/Windows/Fonts/simsun.ttc",     # 宋体
        "C:/Windows/Fonts/simhei.ttf",     # 黑体
        "C:/Windows/Fonts/STKAITI.TTF",   # 华文楷体
        # Linux
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return p
    return None