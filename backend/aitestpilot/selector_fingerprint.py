"""选择器指纹构建器 — 为 Playwright 页面元素生成多策略选择器。

每个交互元素生成至少 3 种候选选择器，按稳定性排序：
data-testid > aria-label > text > CSS > XPath

同时保存元素语义描述和页面上下文，供 AI 视觉推理使用。
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


# 动作轨迹里的定位表达式 → (定位方式, 实参, 链式后缀)。轨迹由 db_worker 的 page
# 包装器生成，形如 locator('#submit') / get_by_placeholder('请输入账号')，链式调用
# 追加为 locator('#a') #b。
_TRACE_LOCATE_METHODS = (
    "locator", "frame_locator", "get_by_role", "get_by_text", "get_by_label",
    "get_by_placeholder", "get_by_alt_text", "get_by_title", "get_by_test_id",
)
_TRACE_LOCATE_RE = re.compile(
    r"^(?P<method>" + "|".join(_TRACE_LOCATE_METHODS) + r")"
    # chain suffix: space-separated from the page wrapper (e.g. locator('#a') #b); dot form also tolerated.
    r"\((?P<arg>.*?)\)(?P<chain>(?:\s+\S+|\.\w+(?:\([^()]*\))?)*)$"
)

# 自愈 Layer 1 用 page.locator() 回退，因此只有这些方式产出的候选可直接消费。
_RAW_SELECTOR_METHODS = ("locator", "frame_locator", "get_by_test_id")


def parse_trace_target(target: str) -> tuple[str, str, str]:
    """把动作轨迹里的定位表达式拆成 (定位方式, 实参, 链式后缀)。

    轨迹只记录定位方式与实参（输入值刻意不记），因此可无损还原为页面上可执行
    的定位调用。无法识别时返回 ``("", "", "")``。
    """
    text = (target or "").strip()
    if not text:
        return "", "", ""
    match = _TRACE_LOCATE_RE.match(text)
    if not match:
        return "", "", ""
    return match.group("method"), match.group("arg"), (match.group("chain") or "").strip()


@dataclass
class SelectorCandidate:
    """单个候选选择器。"""
    selector: str
    strategy: str  # data_testid | aria | text | css | xpath
    stability: str  # highest | high | medium | medium_low | lowest
    # 自愈新增：该候选来自哪次自愈修复（原始失效选择器）。空 = 采集期原生候选。
    # 带此标记的候选是「建议值」——只有人工确认后才允许提为主选择器。
    healed_from: str = ""


@dataclass
class SelectorFingerprint:
    """一个交互元素的完整选择器指纹。"""
    step_index: int
    primary_selector: str
    candidates: list[SelectorCandidate] = field(default_factory=list)
    element_semantic: str = ""  # 人类可读的元素描述
    tag_name: str = ""
    nearby_text: str = ""  # 附近文本（兄弟/父子节点文本）
    page_context: str = ""  # 页面 URL/标题/路由
    created_at: str = ""
    # 自愈修正：主定位器本身已被自愈改写、但尚未人工确认。True 时 primary_selector
    # 仍保留脚本原始表达式（保证 _find_fingerprint 能命中），自愈建议只进 candidates。
    pending_review: bool = False
    # 最近一次自愈把哪个失效选择器换成了什么（人工确认界面的展示数据）
    healed_from: str = ""
    healed_to: str = ""
    healed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": self.step_index,
            "primary_selector": self.primary_selector,
            "candidates": [
                {
                    "selector": c.selector,
                    "strategy": c.strategy,
                    "stability": c.stability,
                    **({"healed_from": c.healed_from} if c.healed_from else {}),
                }
                for c in self.candidates
            ],
            "element_semantic": self.element_semantic,
            "tag_name": self.tag_name,
            "nearby_text": self.nearby_text,
            "page_context": self.page_context,
            "created_at": self.created_at,
            **({"pending_review": True} if self.pending_review else {}),
            **({"healed_from": self.healed_from} if self.healed_from else {}),
            **({"healed_to": self.healed_to} if self.healed_to else {}),
            **({"healed_at": self.healed_at} if self.healed_at else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SelectorFingerprint":
        candidates = [
            SelectorCandidate(
                selector=c["selector"],
                strategy=c.get("strategy", "css"),
                stability=c.get("stability", "medium"),
                healed_from=c.get("healed_from", ""),
            )
            for c in data.get("candidates", [])
        ]
        return cls(
            step_index=data.get("step_index", 0),
            primary_selector=data.get("primary_selector", ""),
            candidates=candidates,
            element_semantic=data.get("element_semantic", ""),
            tag_name=data.get("tag_name", ""),
            nearby_text=data.get("nearby_text", ""),
            page_context=data.get("page_context", ""),
            created_at=data.get("created_at", ""),
            pending_review=bool(data.get("pending_review", False)),
            healed_from=data.get("healed_from", ""),
            healed_to=data.get("healed_to", ""),
            healed_at=data.get("healed_at", ""),
        )


class SelectorFingerprintBuilder:
    """为 Playwright 页面元素构建多策略选择器指纹。

    使用方式：
        builder = SelectorFingerprintBuilder()
        async with async_playwright() as p:
            page = await p.chromium.launch().new_page()
            await page.goto(url)
            fingerprints = await builder.collect_from_page(page, selectors_list)
    """

    # 候选策略优先级（高到低）
    STRATEGY_PRIORITY = [
        ("data_testid", "highest"),
        ("aria", "high"),
        ("text", "medium"),
        ("css", "medium_low"),
        ("xpath", "lowest"),
    ]

    async def build_from_element(
        self,
        page: Any,
        selector: str,
        step_index: int = 0,
    ) -> SelectorFingerprint | None:
        """为页面上的单个元素构建选择器指纹。

        Args:
            page: Playwright Page 对象
            selector: 当前使用的选择器（用于定位元素）
            step_index: 步骤序号

        Returns:
            SelectorFingerprint 或 None（元素不存在时）
        """
        try:
            locator = page.locator(selector).first
            if not await locator.count():
                return None
            return await self._fingerprint_from_element(
                page, locator, step_index, selector, prefer_selector=False
            )
        except Exception:
            return None

    async def _fingerprint_from_element(
        self,
        page: Any,
        element: Any,
        step_index: int,
        source_selector: str,
        *,
        prefer_selector: bool = True,
    ) -> SelectorFingerprint | None:
        """采集元素的完整指纹（候选/语义/上下文）。

        prefer_selector=True（原 build_from_element 语义）：主选择器取候选表首选，
        适合作单一权威定位；False（M2-5 轨迹来源）：主选择器保留脚本原始表达式，
        以满足自愈 ``_find_fingerprint`` 的精确匹配契约。
        """
        tag_name = await element.evaluate("el => el.tagName.toLowerCase()")
        candidates = await self._build_candidates(page, element, source_selector)
        if prefer_selector:
            primary = candidates[0].selector if candidates else source_selector
        else:
            primary = source_selector
        return SelectorFingerprint(
            step_index=step_index,
            primary_selector=primary,
            candidates=candidates,
            element_semantic=await self._describe_element(page, element, tag_name),
            tag_name=tag_name,
            nearby_text=await self._get_nearby_text(page, element),
            page_context=await self._describe_page_context(page),
            created_at=datetime.utcnow().isoformat(),
        )

    async def build_from_locator_target(
        self,
        page: Any,
        target: str,
        step_index: int = 0,
        primary_selector: str = "",
    ) -> "SelectorFingerprint | None":
        """从脚本真实使用的定位表达式构建指纹（M2-5：轨迹来源）。

        与 ``build_from_element`` 的关键差异：``primary_selector`` 保存**脚本里的原始
        定位表达式**，与 Playwright 报错文本里被 ``_extract_failed_selector`` 提取出的
        文本一致——自愈的 ``_find_fingerprint`` 靠这个字符串精确匹配，否则指纹采了也
        用不上。候选选择器仍是可被 ``page.locator()`` 直接消费的真实 CSS/XPath 等。
        """
        method, arg, chain = parse_trace_target(target)
        if not method or not arg:
            return None
        try:
            locator = self._resolve_locator(page, method, arg, chain)
            if locator is None or not await locator.count():
                return None
            return await self._fingerprint_from_element(
                page, locator, step_index, primary_selector or target
            )
        except Exception:  # noqa: BLE001 - 采集失败不影响执行结果
            return None

    @staticmethod
    def _resolve_locator(page: Any, method: str, arg: str, chain: str) -> Any:
        """把轨迹表达式还原为 Playwright locator；链式后缀逐段追加。"""
        # 轨迹里的实参是 Python repr（如 '#submit'），须还原成真实字符串再交给
        # Playwright——否则会带着引号去定位，永远匹配不到元素。
        try:
            value = ast.literal_eval(arg)
        except (ValueError, SyntaxError):
            value = arg.strip("\"'")
        if method == "locator" or method == "frame_locator":
            locator = page.locator(value) if method == "locator" else page.frame_locator(value)
        else:
            getter = getattr(page, method, None)
            if getter is None:
                return None
            locator = getter(value)
        for token in (chain or "").split():
            extra = getattr(locator, token, None)
            locator = extra if extra is not None else locator
        return locator

    async def collect_from_page(
        self,
        page: Any,
        selectors: list[dict[str, Any]],
    ) -> list[SelectorFingerprint]:
        """从页面批量收集选择器指纹。

        Args:
            page: Playwright Page 对象
            selectors: 步骤选择器列表，每项 {"step_index": int, "selector": str}

        Returns:
            指纹列表
        """
        fingerprints: list[SelectorFingerprint] = []
        for item in selectors:
            fp = await self.build_from_element(
                page, item["selector"], item.get("step_index", 0)
            )
            if fp:
                fingerprints.append(fp)
        return fingerprints

    async def collect_from_script_steps(
        self,
        page: Any,
        steps: list[dict[str, Any]],
        base_url: str = "",
    ) -> list[SelectorFingerprint]:
        """从用例步骤中提取选择器并收集指纹。

        遍历步骤中的 selector 字段，对每个有选择器的步骤收集指纹。

        Args:
            page: Playwright Page 对象
            steps: 用例步骤列表
            base_url: 目标页面基础 URL

        Returns:
            指纹列表
        """
        fingerprints: list[SelectorFingerprint] = []
        for i, step in enumerate(steps):
            step_selector = step.get("selector", "")
            if not step_selector:
                # 尝试从 action 中推断选择器
                step_selector = self._infer_selector_from_action(step.get("action", ""))
            if step_selector:
                fp = await self.build_from_element(page, step_selector, step_index=i + 1)
                if fp:
                    fingerprints.append(fp)
        return fingerprints

    async def _build_candidates(
        self, page: Any, element: Any, current_selector: str
    ) -> list[SelectorCandidate]:
        """为元素构建所有候选选择器。"""
        candidates: list[SelectorCandidate] = []

        # 1. data-testid 策略
        testid = await self._try_get_attribute(element, "data-testid") or \
                 await self._try_get_attribute(element, "data-test") or \
                 await self._try_get_attribute(element, "data-test-id")
        if testid:
            candidates.append(SelectorCandidate(
                selector=f'[data-testid="{testid}"]',
                strategy="data_testid",
                stability="highest",
            ))

        # 2. aria-label 策略
        aria_label = await self._try_get_attribute(element, "aria-label")
        if aria_label:
            candidates.append(SelectorCandidate(
                selector=f'[aria-label="{aria_label}"]',
                strategy="aria",
                stability="high",
            ))
        # 也尝试 role + name
        role = await self._try_get_attribute(element, "role")
        if role and aria_label:
            candidates.append(SelectorCandidate(
                selector=f'[role="{role}"][aria-label="{aria_label}"]',
                strategy="aria",
                stability="high",
            ))

        # 3. text 策略
        text_content = await self._try_text_content(element)
        if text_content and len(text_content) < 80:
            escaped = text_content.replace('"', '\\"')
            candidates.append(SelectorCandidate(
                selector=f'text="{escaped}"',
                strategy="text",
                stability="medium",
            ))
            tag = await element.evaluate("el => el.tagName.toLowerCase()")
            candidates.append(SelectorCandidate(
                selector=f'{tag}:has-text("{escaped}")',
                strategy="text",
                stability="medium",
            ))

        # 4. CSS 策略
        css = await self._build_css_selector(element, current_selector)
        if css and css != current_selector:
            candidates.append(SelectorCandidate(
                selector=css,
                strategy="css",
                stability="medium_low",
            ))

        # 5. XPath 策略（兜底）
        xpath = await self._build_xpath(element)
        if xpath:
            candidates.append(SelectorCandidate(
                selector=xpath,
                strategy="xpath",
                stability="lowest",
            ))

        # 确保当前选择器也在候选列表中
        if current_selector and not any(c.selector == current_selector for c in candidates):
            candidates.insert(0, SelectorCandidate(
                selector=current_selector,
                strategy="css",
                stability="medium",
            ))

        return candidates

    async def _describe_element(self, page: Any, element: Any, tag_name: str) -> str:
        """生成人类可读的元素描述。"""
        try:
            text = await self._try_text_content(element) or ""
            placeholder = await self._try_get_attribute(element, "placeholder") or ""
            input_type = await self._try_get_attribute(element, "type") or ""
            role = await self._try_get_attribute(element, "role") or ""
            aria_label = await self._try_get_attribute(element, "aria-label") or ""

            parts = [f"<{tag_name}>"]
            if input_type:
                parts.append(f"type={input_type}")
            if placeholder:
                parts.append(f'placeholder="{placeholder[:50]}"')
            if text:
                parts.append(f'text="{text[:80]}"')
            if role:
                parts.append(f'role="{role}"')
            if aria_label:
                parts.append(f'aria-label="{aria_label[:80]}"')
            return " ".join(parts)
        except Exception:
            return f"<{tag_name}>"

    async def _get_nearby_text(self, page: Any, element: Any) -> str:
        """获取元素附近的文本内容（标签、兄弟节点文本）。"""
        try:
            # 尝试获取父元素的文本（截断到 200 字符）
            parent_text = await element.evaluate("""el => {
                const parent = el.parentElement;
                if (!parent) return '';
                return (parent.textContent || '').trim().substring(0, 200);
            }""")
            # 尝试获取前面 label 的文本
            label_text = await element.evaluate("""el => {
                const id = el.getAttribute('id');
                if (id) {
                    const label = document.querySelector(`label[for="${id}"]`);
                    if (label) return label.textContent?.trim() || '';
                }
                const prevLabel = el.closest('label');
                if (prevLabel) return prevLabel.textContent?.trim() || '';
                return '';
            }""")
            return (label_text or parent_text or "")[:200]
        except Exception:
            return ""

    async def _describe_page_context(self, page: Any) -> str:
        """描述页面上下文。"""
        try:
            url = page.url
            title = await page.title()
            return f"URL: {url}\nTitle: {title}"
        except Exception:
            return ""

    # ---- 私有辅助方法 ----

    async def _try_get_attribute(self, element: Any, attr: str) -> str:
        try:
            val = await element.get_attribute(attr)
            return (val or "").strip()
        except Exception:
            return ""

    async def _try_text_content(self, element: Any) -> str:
        try:
            text = await element.text_content()
            return (text or "").strip()
        except Exception:
            return ""

    async def _build_css_selector(self, element: Any, fallback: str) -> str:
        """构建有意义的 CSS 选择器。"""
        try:
            css = await element.evaluate("""el => {
                // 优先使用 ID
                if (el.id) return `#${CSS.escape(el.id)}`;

                // 尝试构建有意义的类名选择器
                const classes = Array.from(el.classList).filter(c =>
                    c && !c.startsWith('_') && !c.match(/^[a-z]{1,2}$/) && c.length < 40
                );
                if (classes.length > 0) {
                    const tag = el.tagName.toLowerCase();
                    return `${tag}.${classes.slice(0, 2).map(c => CSS.escape(c)).join('.')}`;
                }

                // 回退到标签 + nth-child
                const parent = el.parentElement;
                if (parent) {
                    const tag = el.tagName.toLowerCase();
                    const siblings = Array.from(parent.children).filter(
                        c => c.tagName === el.tagName
                    );
                    if (siblings.length > 1) {
                        const idx = siblings.indexOf(el) + 1;
                        return `${tag}:nth-of-type(${idx})`;
                    }
                }
                return el.tagName.toLowerCase();
            }""")
            return css or fallback
        except Exception:
            return fallback

    async def _build_xpath(self, element: Any) -> str:
        """构建 XPath 表达式。"""
        try:
            xpath = await element.evaluate("""el => {
                function getXPath(el) {
                    if (el.id) return `//*[@id="${el.id}"]`;
                    if (el === document.body) return '/html/body';
                    let ix = 0;
                    const siblings = el.parentNode ? el.parentNode.childNodes : [];
                    for (let i = 0; i < siblings.length; i++) {
                        const sibling = siblings[i];
                        if (sibling === el) {
                            const tag = el.tagName.toLowerCase();
                            return getXPath(el.parentNode) + '/' + tag +
                                '[' + (ix + 1) + ']';
                        }
                        if (sibling.nodeType === 1 && sibling.tagName === el.tagName) {
                            ix++;
                        }
                    }
                }
                return getXPath(el);
            }""")
            return xpath or ""
        except Exception:
            return ""

    def _infer_selector_from_action(self, action: str) -> str:
        """从步骤 action 描述中推断可能的选择器。"""
        if not action:
            return ""
        action_lower = action.lower()
        # 常见 UI 操作模式
        if "点击" in action or "click" in action_lower:
            # 尝试提取按钮/链接文本
            import re
            text_match = re.search(r'["""]([^"""]+)["\"]', action)
            if text_match:
                return f'text="{text_match.group(1)}"'
            btn_match = re.search(r'(?:点击|click)\s*["\']?([^"\']+)["\']?\s*(?:按钮|button)', action)
            if btn_match:
                return f'button:has-text("{btn_match.group(1).strip()}")'
        if "输入" in action or "type" in action_lower or "fill" in action_lower:
            return "input, textarea, [contenteditable]"
        return ""


def fingerprints_to_json(fingerprints: list[SelectorFingerprint]) -> str:
    """将指纹列表序列化为 JSON 字符串。"""
    return json.dumps([fp.to_dict() for fp in fingerprints], ensure_ascii=False)


def fingerprints_from_json(json_str: str) -> list[SelectorFingerprint]:
    """从 JSON 字符串反序列化指纹列表。"""
    try:
        data = json.loads(json_str)
        return [SelectorFingerprint.from_dict(item) for item in data]
    except (json.JSONDecodeError, TypeError):
        return []
