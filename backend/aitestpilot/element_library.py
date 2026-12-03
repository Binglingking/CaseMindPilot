"""M5-1 页面探索 + 元素库：把被测系统的真实元素采集为「可被步骤引用的资产」。

设计依据：docs/M5_UI自动化方案调研_2026-09-21.md

核心原则（调研结论里的「接地 / grounding」）：
  编排、录制、自愈三个环节引用的元素，都必须来自这里采集过的真实元素库；
  禁止让 AI 从需求文本凭空生成选择器。元素库里每个元素带多策略候选，
  候选只使用 ``page.locator()`` 能直接消费的形式（CSS / text / xpath）。

本模块**永不抛出**——探索失败/单页失败都降级返回，绝不阻断调用方。
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

# 单页最多采集的元素数（长列表页面防爆量）
_MAX_ELEMENTS_PER_PAGE = 200

# 交互元素采集：一次 evaluate 往返拿到属性 + 唯一 CSS 路径。
# 只收可见元素；文本截断；优先级属性全部带出，供 Python 侧生成候选。
_COLLECT_ELEMENTS_JS = """() => {
  const vis = (el) => {
    const s = window.getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const clean = (t) => (t || '').trim().replace(/\\s+/g, ' ');
  const cssPath = (el) => {
    if (el.id) {
      const byId = '#' + CSS.escape(el.id);
      try { if (document.querySelectorAll(byId).length === 1) return byId; } catch (e) {}
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.body) {
      let part = node.tagName.toLowerCase();
      const testid = node.getAttribute('data-testid') || node.getAttribute('data-test');
      if (testid) return '[data-testid="' + testid + '"]';
      if (node.parentElement) {
        const siblings = [...node.parentElement.children]
          .filter((c) => c.tagName === node.tagName);
        if (siblings.length > 1) {
          part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
        }
      }
      parts.unshift(part);
      node = node.parentElement;
      if (parts.length >= 4) break;
    }
    return parts.join(' > ');
  };
  const nodes = [...document.querySelectorAll(
    'input, textarea, select, button, a[href], [role=button], [role=link], [role=tab],' +
    ' [role=checkbox], [role=radio], [role=combobox], [onclick], [contenteditable=true]'
  )].filter(vis).slice(0, 200);
  const items = nodes.map((el) => ({
    tag: el.tagName.toLowerCase(),
    type: el.type || '',
    id: el.id || '',
    name: el.name || '',
    placeholder: clean(el.placeholder).slice(0, 60),
    aria: clean(el.getAttribute('aria-label')).slice(0, 60),
    testid: el.getAttribute('data-testid') || el.getAttribute('data-test') || '',
    role: el.getAttribute('role') || '',
    text: clean(el.innerText || el.value || el.getAttribute('aria-label')).slice(0, 60),
    href: el.href || '',
    cssPath: cssPath(el),
  }));
  return { title: clean(document.title), url: location.href, elements: items };
}"""


def _slug(text: str, fallback: str = "el") -> str:
    """把任意文本压成可读 slug（stable_key 用）；非 ASCII 字符保留中文。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "-", (text or "").strip().lower())
    cleaned = cleaned.strip("-")
    return cleaned[:48] or fallback


def build_candidates(el: dict[str, Any]) -> list[dict[str, str]]:
    """为采集到的元素生成多策略候选选择器（按稳定性降序）。

    候选必须能被 ``page.locator()`` 直接消费——这与 M2-5 指纹采集的候选口径
    一致，自愈 Layer 1 也复用同一批候选。
    """
    candidates: list[dict[str, str]] = []

    def add(selector: str, strategy: str, stability: str) -> None:
        if selector and selector not in {c["selector"] for c in candidates}:
            candidates.append(
                {"selector": selector, "strategy": strategy, "stability": stability}
            )

    testid = (el.get("testid") or "").strip()
    if testid:
        add(f'[data-testid="{testid}"]', "data_testid", "highest")

    aria = (el.get("aria") or "").strip()
    if aria:
        add(f'[aria-label="{aria}"]', "aria", "high")

    name_attr = (el.get("name") or "").strip()
    if name_attr:
        add(f'{el.get("tag", "input")}[name="{name_attr}"]', "css", "high")

    placeholder = (el.get("placeholder") or "").strip()
    if placeholder:
        add(f'[placeholder="{placeholder}"]', "css", "medium")

    el_id = (el.get("id") or "").strip()
    if el_id:
        add(f"#{el_id}", "css", "medium")

    text = (el.get("text") or "").strip()
    if text and len(text) <= 40:
        escaped = text.replace('"', '\\"')
        add(f'text="{escaped}"', "text", "medium")

    role = (el.get("role") or "").strip()
    if role and text:
        add(f'[role="{role}"][aria-label="{aria}"]' if aria else f'[role="{role}"]',
            "aria", "medium")

    css_path = (el.get("cssPath") or "").strip()
    if css_path:
        add(css_path, "css", "medium_low")

    return candidates


def _element_name(el: dict[str, Any]) -> str:
    """人类可读的元素名（元素库列表展示 + 编排时给人看）。"""
    for key in ("aria", "placeholder", "text", "name", "id", "testid"):
        value = (el.get(key) or "").strip()
        if value:
            return value[:120]
    return f'{el.get("tag", "元素")}'


def _stable_key(el: dict[str, Any], used: set[str]) -> str:
    """生成页面内唯一稳定键（如 ``username`` / ``submit-2``）。"""
    basis = (
        (el.get("testid") or "").strip()
        or (el.get("name") or "").strip()
        or (el.get("aria") or "").strip()
        or (el.get("placeholder") or "").strip()
        or (el.get("text") or "").strip()
        or (el.get("id") or "").strip()
        or (el.get("tag") or "el")
    )
    base = _slug(basis) or "el"
    key = base
    index = 2
    while key in used:
        key = f"{base}-{index}"
        index += 1
    used.add(key)
    return key


def elements_from_snapshot(page_data: dict[str, Any]) -> list[dict[str, Any]]:
    """把一次 evaluate 结果转成元素库条目（纯函数，便于单测）。"""
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for el in (page_data.get("elements") or [])[:_MAX_ELEMENTS_PER_PAGE]:
        candidates = build_candidates(el)
        if not candidates:
            continue  # 无法定位的元素不进元素库（编排时引用不了）
        out.append({
            "name": _element_name(el),
            "stable_key": _stable_key(el, used),
            "role": (el.get("role") or el.get("type") or el.get("tag") or "").strip(),
            "tag_name": el.get("tag", ""),
            "label": (el.get("aria") or el.get("placeholder") or el.get("text") or "").strip()[:200],
            "primary_selector": candidates[0]["selector"],
            "candidates": candidates,
            "source": "EXPLORED",
        })
    return out


async def collect_page_elements(page: Any) -> dict[str, Any]:
    """采集当前页面的元素（尽力而为；失败返回空结构）。"""
    try:
        data = await page.evaluate(_COLLECT_ELEMENTS_JS)
    except Exception:  # noqa: BLE001 - 采集失败视为空页
        return {"title": "", "url": "", "elements": []}
    if not isinstance(data, dict):
        return {"title": "", "url": "", "elements": []}
    return data


async def explore_pages(
    base_url: str,
    credentials: dict[str, Any] | None = None,
    *,
    browser: str = "chromium",
    headless: bool = True,
    viewport: tuple[int, int] = (1440, 900),
    timeout_s: float = 120.0,
    max_pages: int = 8,
    settle_ms: int = 1500,
) -> dict[str, Any]:
    """探索被测系统：入口页 → （如需）自动登录 → 跟踪菜单页，逐页采集元素。

    复用 ``page_snapshot`` 的登录与导航启发式（同一套日志/凭证口径），
    差别只在采集粒度：这里要的是**元素库**（带多策略候选），不是提示词用的概览。
    """
    import asyncio

    from backend.aitestpilot.page_snapshot import (
        _candidate_links,
        _collect as _collect_structure,
        _probe_login_page,
        _try_login,
    )

    result: dict[str, Any] = {
        "pages": [], "login_attempted": False, "login_succeeded": False, "error": "",
    }
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            launcher = getattr(pw, browser or "chromium")
            brw = await launcher.launch(headless=headless)
            context = await brw.new_context(
                viewport={"width": viewport[0], "height": viewport[1]}
            )
            page = await context.new_page()
            try:
                async with asyncio.timeout(timeout_s):
                    creds = credentials if isinstance(credentials, dict) else {}
                    await page.goto(base_url, wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(settle_ms)
                    home = await collect_page_elements(page)

                    has_login_form = any(
                        el.get("type") == "password" for el in home.get("elements", [])
                    )
                    structure = await _collect_structure(page)

                    if has_login_form:
                        # 先把登录页本身收进元素库——登录成功后页面会切走，
                        # 登录表单随后无从采集（录制脚本里的账号/密码/登录按钮
                        # 就接地不上）。这是「先探索、后登录」而非「登录完再看」。
                        if home.get("elements"):
                            result["pages"].append(home)
                        if creds:
                            result["login_attempted"] = True
                            result["login_succeeded"] = await _try_login(
                                page, structure.get("inputs", []), creds
                            )
                            await page.wait_for_timeout(settle_ms)
                            home = await collect_page_elements(page)
                            structure = await _collect_structure(page)
                        result["pages"].append(home)
                    else:
                        login_page = await _probe_login_page(page, base_url, settle_ms)
                        if login_page is not None:
                            result["pages"].append({
                                "title": login_page.get("title", ""),
                                "url": login_page.get("url", ""),
                                "elements": (await collect_page_elements(page)).get(
                                    "elements", []
                                ),
                            })
                            if creds:
                                result["login_attempted"] = True
                                result["login_succeeded"] = await _try_login(
                                    page, login_page.get("inputs", []), creds
                                )
                                await page.wait_for_timeout(settle_ms)
                                home = await collect_page_elements(page)
                                structure = await _collect_structure(page)
                            result["pages"].append(home)
                        else:
                            result["pages"].append(home)

                    if result["login_succeeded"]:
                        for href in _candidate_links(structure, base_url, max_pages):
                            try:
                                resp = await page.goto(
                                    href, wait_until="domcontentloaded", timeout=15000
                                )
                                if resp is not None and resp.status >= 400:
                                    continue
                                await page.wait_for_timeout(settle_ms)
                                data = await collect_page_elements(page)
                                if data.get("elements"):
                                    result["pages"].append(data)
                            except Exception:  # noqa: BLE001 - 单页失败跳过
                                continue
            finally:
                try:
                    await context.close()
                    await brw.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as error:  # noqa: BLE001 - 探索失败降级，不阻断
        result["error"] = f"{type(error).__name__}: {error}"
    return result


def page_label(page_data: dict[str, Any], base_url: str = "") -> str:
    """页面显示名：优先标题，其次路径。"""
    title = (page_data.get("title") or "").strip()
    if title:
        return title[:200]
    url = (page_data.get("url") or base_url or "").strip()
    try:
        parts = urlsplit(url)
        return (parts.path or parts.netloc or url)[:200]
    except Exception:  # noqa: BLE001
        return url[:200]
