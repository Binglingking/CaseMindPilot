"""页面感知脚本生成（M2-6，2026-09-07 用户同意新增）：抓取被测系统真实页面结构，
注入脚本生成提示词——从「盲猜选择器」变「看着真实 DOM 写选择器」。

背景（冒烟实测）：脚本盲猜 get_by_placeholder("请输入账号")，真实 SPA 登录页上
不存在该 placeholder，46 用例全部死在登录第一步。真实被测系统比试用环境更复杂
（先进登录页、再进各测试页），因此抓取必须：

  1. 无凭证也能用——至少抓到真实登录页结构（本次失败的直接解药）；
  2. 有凭证则自动登录后抓首页 + 前几层导航页（真实菜单/链接是脚本导航的路标）；
  3. 尽力而为——打不开/超时/登录失败一律降级返回部分结果，绝不抛出阻断流水线。

凭证安全：credentials 只在本模块内用于自动登录，不写入快照、不打日志。
"""
from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit

# 登录提交按钮文本特征（中英文常见形态，小写匹配）
_LOGIN_BUTTON_HINTS = ("登录", "登陆", "log in", "login", "sign in", "submit", "进入")
# 用户名字段特征（placeholder/aria-label/name，小写匹配）
_USERNAME_FIELD_HINTS = ("用户", "账号", "帐号", "user", "account", "email",
                         "邮箱", "手机", "phone", "mobile")
# 凭证字典里可接受的用户名/密码键名（用户在测试环境对话框里自由填写 JSON）
_USERNAME_KEYS = ("username", "user", "account", "email", "phone", "mobile", "账号", "用户名")
_PASSWORD_KEYS = ("password", "pwd", "pass", "密码")
# 入口页没有登录表单时探测的常见登录路径（真实系统通常强制先登录；试用站登录页在独立路由）
_LOGIN_PATH_CANDIDATES = ("/login", "/signin", "/sign-in", "/auth/login", "/user/login")

# 单页元素采集（一次 evaluate 往返；只收可见元素，各清单截断防爆量）
_COLLECT_JS = """() => {
  const vis = (el) => {
    const s = window.getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const clean = (t) => (t || '').trim().replace(/\\s+/g, ' ');
  const inputs = [...document.querySelectorAll('input, textarea')].filter(vis).slice(0, 20)
    .map((el) => ({
      type: el.type || '',
      placeholder: clean(el.placeholder).slice(0, 40),
      aria: clean(el.getAttribute('aria-label')).slice(0, 40),
      name: el.name || '',
    }));
  const buttons = [...document.querySelectorAll(
      'button, [role=button], input[type=submit], input[type=button]')].filter(vis).slice(0, 20)
    .map((el) => clean(el.innerText || el.value || el.getAttribute('aria-label')).slice(0, 24))
    .filter(Boolean);
  const links = [...document.querySelectorAll('a[href]')].filter(vis).slice(0, 60)
    .map((a) => ({ text: clean(a.innerText).slice(0, 30), href: a.href }))
    .filter((l) => l.text && l.href && !l.href.startsWith('javascript'));
  return { title: clean(document.title), url: location.href, inputs, buttons, links };
}"""


def _match_hint(text: str, hints: tuple[str, ...]) -> bool:
    low = (text or "").lower()
    return any(h in low for h in hints)


def _pick_credential(credentials: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = credentials.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _candidate_links(home: dict[str, Any], base_url: str, max_pages: int) -> list[str]:
    """从首页链接里挑「菜单式」导航页：同源、路径浅、有文本；去重后截断。"""
    base = urlsplit(base_url)
    seen: set[str] = set()
    base_path = (base.path or "").rstrip("/")
    out: list[str] = []
    for link in home.get("links", []):
        parts = urlsplit(link.get("href") or "")
        if parts.scheme not in ("http", "https") or parts.netloc != base.netloc:
            continue
        path = (parts.path or "").rstrip("/")
        if not path or path == base_path:
            continue
        if path in seen:
            continue
        # 子路径部署（/v2/app/）下深度相对 base 计算；base 子树外的链接视为异己剔除
        if base_path and path.startswith(base_path + "/"):
            rel = path[len(base_path):]
        elif not base_path:
            rel = path
        else:
            continue
        # 菜单链接特征：相对路径不超过 2 段，文本短（菜单而非内容标题）
        segments = [s for s in rel.split("/") if s]
        if len(segments) > 2 or len(link.get("text") or "") > 20:
            continue
        seen.add(path)
        out.append(f"{parts.scheme}://{parts.netloc}{path}")
        if len(out) >= max_pages:
            break
    return out


async def _collect(page: Any) -> dict[str, Any]:
    data = await page.evaluate(_COLLECT_JS)
    return data if isinstance(data, dict) else {}


async def _try_login(page: Any, inputs: list[dict], credentials: dict[str, Any]) -> bool:
    """启发式自动登录：用户名框（提示词匹配或首个可见文本框）+ 密码框 + 登录按钮/回车。"""
    username = _pick_credential(credentials, _USERNAME_KEYS)
    password = _pick_credential(credentials, _PASSWORD_KEYS)
    if not username or not password:
        return False

    async def _fill_user() -> bool:
        hinted = [i for i in inputs
                  if i.get("type") != "password"
                  and _match_hint(" ".join(filter(None, [i.get("placeholder"), i.get("aria"),
                                                         i.get("name")])), _USERNAME_FIELD_HINTS)]
        candidates = hinted or [i for i in inputs
                                if i.get("type") not in ("password", "hidden", "checkbox", "radio")]
        if not candidates:
            return False
        c = candidates[0]
        sel = f'input[name="{c["name"]}"]' if c.get("name") else (
            f'input[placeholder="{c["placeholder"]}"]' if c.get("placeholder") else "input:visible")
        try:
            await page.locator(sel).first.fill(username, timeout=5000)
            return True
        except Exception:  # noqa: BLE001 - 选择器命中失败就换策略，不阻断
            return False

    if not await _fill_user():
        return False
    try:
        await page.locator('input[type="password"]:visible').first.fill(password, timeout=5000)
    except Exception:  # noqa: BLE001
        return False

    # 提交：优先按钮文本匹配，回车兜底
    submitted = False
    try:
        btn = page.locator(
            ", ".join([f'button:has-text("{h}")' for h in _LOGIN_BUTTON_HINTS])
            + ['[role=button]', 'input[type=submit]']
        ).first
        await btn.click(timeout=5000)
        submitted = True
    except Exception:  # noqa: BLE001
        pass
    if not submitted:
        try:
            await page.locator('input[type="password"]:visible').first.press("Enter", timeout=5000)
        except Exception:  # noqa: BLE001
            return False
    try:
        await page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:  # noqa: BLE001
        pass
    await page.wait_for_timeout(2000)  # SPA 登录后渲染余量
    # 成功启发式：密码框消失（跳转/弹层关闭）
    try:
        return await page.locator('input[type="password"]:visible').count() == 0
    except Exception:  # noqa: BLE001
        return False


async def _follow_links(page: Any, home: dict[str, Any], base_url: str,
                        max_pages: int, settle_ms: int) -> list[dict[str, Any]]:
    """登录后跟踪菜单式导航页，逐页采集结构（单页失败跳过）。"""
    pages: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for href in _candidate_links(home, base_url, max_pages):
        try:
            resp = await page.goto(href, wait_until="domcontentloaded", timeout=15000)
            if resp is not None and resp.status >= 400:
                continue  # 404 等错误页不进快照
            await page.wait_for_timeout(settle_ms)
            data = await _collect(page)
            key = (data.get("url") or href).rstrip("/")
            if key in seen_urls:
                continue
            seen_urls.add(key)
            pages.append(data)
        except Exception:  # noqa: BLE001 - 单页失败不影响其余页面
            continue
    return pages


async def _probe_login_page(
    page: Any, base_url: str, settle_ms: int,
) -> dict[str, Any] | None:
    """入口页没有登录表单时，探测常见登录路径；命中（出现密码框）返回该页结构。"""
    for path in _LOGIN_PATH_CANDIDATES:
        try:
            resp = await page.goto(f"{base_url.rstrip('/')}{path}",
                                   wait_until="domcontentloaded", timeout=8000)
            if resp is not None and resp.status >= 400:
                continue
            await page.wait_for_timeout(settle_ms)
            data = await _collect(page)
            if any(i.get("type") == "password" for i in data.get("inputs", [])):
                return data
        except Exception:  # noqa: BLE001 - 单个候选路径失败继续下一个
            continue
    return None


async def capture_page_structure(
    base_url: str,
    credentials: dict[str, Any] | None = None,
    *,
    browser: str = "chromium",
    headless: bool = True,
    viewport: tuple[int, int] = (1440, 900),
    timeout_s: float = 90.0,
    max_pages: int = 8,
    settle_ms: int = 1500,
) -> dict[str, Any]:
    """抓取被测系统页面结构。**永不抛出**——任何异常都降级为 {"error": ...} 返回。"""
    result: dict[str, Any] = {"pages": [], "login_attempted": False,
                              "login_succeeded": False, "error": ""}
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            launcher = getattr(pw, browser or "chromium")
            brw = await launcher.launch(headless=headless)
            context = await brw.new_context(viewport={"width": viewport[0], "height": viewport[1]})
            page = await context.new_page()
            try:
                async with asyncio.timeout(timeout_s):
                    creds = credentials if isinstance(credentials, dict) else {}
                    await page.goto(base_url, wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(settle_ms)
                    home = await _collect(page)
                    has_login_form = any(
                        i.get("type") == "password" for i in home.get("inputs", []))

                    if has_login_form:
                        # 入口即登录页（真实系统常见形态：先进登录页再进测试页）
                        if creds:
                            result["login_attempted"] = True
                            result["login_succeeded"] = await _try_login(
                                page, home.get("inputs", []), creds)
                            await page.wait_for_timeout(settle_ms)
                            home = await _collect(page)  # 登录后的首页/概览
                        result["pages"].append(home)
                    else:
                        # 入口无登录表单：探测常见登录路径（无凭证也抓结构，供 AI 修正登录选择器）
                        login_page = await _probe_login_page(page, base_url, settle_ms)
                        if login_page is not None:
                            result["pages"].append(login_page)
                            if creds:
                                result["login_attempted"] = True
                                result["login_succeeded"] = await _try_login(
                                    page, login_page.get("inputs", []), creds)
                                await page.wait_for_timeout(settle_ms)
                                home = await _collect(page)
                            result["pages"].append(home)
                        else:
                            result["pages"].append(home)  # 公开站点/无需登录

                    if result["login_succeeded"]:
                        result["pages"].extend(
                            await _follow_links(page, home, base_url, max_pages, settle_ms))
            finally:
                try:
                    await context.close()
                    await brw.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as error:  # noqa: BLE001 - 尽力而为：抓取失败降级不抛
        result["error"] = f"{type(error).__name__}: {error}"
        # 部分成功时保留已抓到的页面
    return result


def format_page_context(snapshot: dict[str, Any] | None, budget: int = 4000) -> str:
    """把快照压成提示词友好的紧凑文本；空/失败快照返回空串（调用方退回盲写模式）。"""
    if not isinstance(snapshot, dict) or snapshot.get("error") or not snapshot.get("pages"):
        return ""

    if snapshot.get("login_succeeded"):
        login_note = "自动登录：成功"
    elif snapshot.get("login_attempted"):
        login_note = "自动登录：尝试失败（凭证可能不对，脚本不要假设已登录）"
    else:
        login_note = "未尝试（未配置凭证或页面无登录表单）"

    lines: list[str] = [f"[登录状态] {login_note}"]
    for idx, page_data in enumerate(snapshot.get("pages", []), start=1):
        inputs = page_data.get("inputs") or []
        buttons = [b for b in (page_data.get("buttons") or []) if b]
        links = page_data.get("links") or []
        seg = [f"页面{idx} 「{page_data.get('title') or ''}」 {page_data.get('url') or ''}"]
        if inputs:
            parts = []
            for i in inputs:
                desc = {"password": "密码"}.get(i.get("type") or "", "文本")
                label = i.get("placeholder") or i.get("aria") or i.get("name") or ""
                parts.append(f"[{desc}{' placeholder=' + repr(label) if label else ''}]")
            seg.append("  输入框: " + " ".join(parts[:12]))
        if buttons:
            seg.append("  按钮: " + "、".join(buttons[:12]))
        if links:
            seen: set[str] = set()
            pairs = []
            for l in links:
                text = l.get("text") or ""
                if text in seen:
                    continue
                seen.add(text)
                href = l.get("href") or ""
                pairs.append(f"{text}→{href}" if len(href) <= 80 else f"{text}→{href[:77]}…")
                if len(pairs) >= 25:
                    break
            seg.append("  链接: " + "  ".join(pairs))
        lines.extend(seg)
    return "\n".join(lines)[:budget]