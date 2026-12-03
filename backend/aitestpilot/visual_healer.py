"""AI 视觉推理自愈器 — Layer 2 自愈策略。

当所有候选选择器（Layer 1）都失效时，将页面截图和 DOM 结构发送给 LLM，
让 AI 推理"哪个元素最像原来的目标"，返回新的 Playwright 选择器。

设计原则：
- 15 秒超时，不阻塞整体执行流程
- 对纯文本 LLM 降级为仅 DOM 分析
- 返回 None 时自动进入 Layer 3（人工介入）
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class HealResult:
    """AI 视觉推理自愈结果。"""
    selector: str = ""
    confidence: float = 0.0
    reasoning: str = ""
    strategy: str = "ai_visual"  # ai_visual | ai_dom_only | failed

    @property
    def success(self) -> bool:
        return bool(self.selector and self.selector != "NONE")


class VisualSelectorHealer:
    """Layer 2 自愈：通过 AI 分析页面截图和 DOM 找到目标元素。

    使用方式：
        healer = VisualSelectorHealer()
        result = await healer.heal(
            dom_snapshot="<div>...</div>",
            original_element_desc="<button> 登录按钮",
            screenshot_base64=None,  # 可选
        )
    """

    def __init__(self, timeout_seconds: int = 15):
        self.timeout_seconds = timeout_seconds

    async def heal(
        self,
        dom_snapshot: str,
        original_element_desc: str,
        original_selector: str = "",
        tag_name: str = "",
        nearby_text: str = "",
        page_context: str = "",
        screenshot_base64: str | None = None,
    ) -> HealResult:
        """调用 LLM 分析页面，找到目标元素的新选择器。

        Args:
            dom_snapshot: 当前页面 DOM 结构（简化版，截断到 4000 字符）
            original_element_desc: 原始元素的人类可读描述
            original_selector: 原始失效的选择器
            tag_name: 原始元素的标签名
            nearby_text: 原始元素附近的文本
            page_context: 页面 URL/标题
            screenshot_base64: 页面截图的 base64 编码（可选，视觉模型使用）

        Returns:
            HealResult，包含新选择器或失败标记
        """
        try:
            prompt = self._build_prompt(
                dom_snapshot=dom_snapshot,
                original_element_desc=original_element_desc,
                original_selector=original_selector,
                tag_name=tag_name,
                nearby_text=nearby_text,
                page_context=page_context,
            )

            messages = self._build_messages(prompt, screenshot_base64)

            # 带超时的 LLM 调用
            response = await asyncio.wait_for(
                self._call_llm(messages),
                timeout=self.timeout_seconds,
            )

            return self._parse_response(response)

        except asyncio.TimeoutError:
            return HealResult(
                selector="",
                confidence=0.0,
                reasoning=f"AI 视觉推理超时（>{self.timeout_seconds}s），进入人工介入队列",
                strategy="failed",
            )
        except Exception as e:
            return HealResult(
                selector="",
                confidence=0.0,
                reasoning=f"AI 视觉推理异常：{str(e)[:200]}",
                strategy="failed",
            )

    def _build_prompt(
        self,
        dom_snapshot: str,
        original_element_desc: str,
        original_selector: str,
        tag_name: str,
        nearby_text: str,
        page_context: str,
    ) -> str:
        """构建 LLM prompt。"""
        return f"""你是一个 Web 自动化测试专家。一个测试脚本的 Playwright 选择器失效了，需要在当前页面中重新定位目标元素。

## 原始元素信息
- 元素语义描述：{original_element_desc}
- 原始选择器：{original_selector}
- 元素标签类型：{tag_name or "未知"}
- 附近文本内容：{nearby_text or "无"}

## 当前页面 DOM 结构（简化）
{dom_snapshot[:4000]}

## 页面上下文
{page_context or "未知"}

## 任务
请从当前页面 DOM 中找到与原始元素描述最匹配的元素，返回一个精确的 CSS 选择器或 Playwright 定位器。

## 选择器优先级
1. [data-testid="..."] 或 [data-test="..."]
2. [aria-label="..."] 或 role="..." + accessible name
3. text="..." 或 :has-text("...")
4. 有意义的 CSS 类名组合
5. 层级选择器（父元素 + 子元素组合）

## 输出格式
返回 JSON 对象：
{{"selector": "新的CSS选择器", "confidence": 0.0-1.0, "reasoning": "选择这个元素的理由"}}

如果找不到任何匹配元素，返回：
{{"selector": "NONE", "confidence": 0.0, "reasoning": "找不到的原因"}}

只返回 JSON，不要任何其他文本。"""

    def _build_messages(
        self, prompt: str, screenshot_base64: str | None
    ) -> list[dict[str, Any]]:
        """构建 LLM 消息列表。如果有截图，使用多模态格式。"""
        if screenshot_base64:
            # 视觉模型：同时发送图片和文本
            return [{
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{screenshot_base64}"},
                    },
                    {"type": "text", "text": prompt},
                ],
            }]
        else:
            # 纯文本模型
            return [{"role": "user", "content": prompt}]

    async def _call_llm(self, messages: list[dict[str, Any]]) -> str:
        """调用 LLM。"""
        # model/base_url 不传：由 chat_completion 从 ATP settings 表补齐（用户配置优先）
        from backend.core.llm import chat_completion

        return await chat_completion(
            messages=messages,
            response_format={"type": "json_object"},
        )

    def _parse_response(self, response: str) -> HealResult:
        """解析 LLM 响应。"""
        try:
            data = json.loads(response)
            selector = str(data.get("selector", "")).strip()
            confidence = float(data.get("confidence", 0.0))
            reasoning = str(data.get("reasoning", ""))[:500]
            return HealResult(
                selector=selector,
                confidence=confidence,
                reasoning=reasoning,
                strategy="ai_visual",
            )
        except (json.JSONDecodeError, ValueError, TypeError):
            # 尝试从纯文本中提取选择器
            import re
            text = response.strip()
            # 查找常见的 CSS 选择器模式
            patterns = [
                r'\[data-testid="[^"]*"\]',
                r'\[aria-label="[^"]*"\]',
                r'text="[^"]*"',
                r'[a-z]+\[[^\]]+\]',
                r'[a-z]+\.[a-z-]+',
                r'#[a-z-]+',
            ]
            for pattern in patterns:
                match = re.search(pattern, text)
                if match:
                    return HealResult(
                        selector=match.group(0),
                        confidence=0.5,
                        reasoning="从 AI 响应文本中提取的选择器",
                        strategy="ai_dom_only",
                    )
            return HealResult(
                selector="",
                confidence=0.0,
                reasoning=f"无法解析 AI 响应：{text[:200]}",
                strategy="failed",
            )


async def capture_dom_snapshot(page: Any) -> str:
    """从 Playwright 页面捕获简化的 DOM 快照。

    只保留交互元素（按钮、输入框、链接、表单元素）的结构信息，
    去除样式和脚本，截断到合理长度。
    """
    try:
        snapshot = await page.evaluate("""() => {
            const interactiveSelectors = [
                'button', 'a', 'input', 'textarea', 'select', 'option',
                '[role="button"]', '[role="link"]', '[role="textbox"]',
                '[role="combobox"]', '[role="checkbox"]', '[role="radio"]',
                '[onclick]', '[data-testid]', '[data-test]',
                'form', 'label', 'nav', 'header', 'main', 'footer',
            ];

            function getSimplifiedHTML(el, depth = 0) {
                if (depth > 5) return '';
                const tag = el.tagName?.toLowerCase() || '';
                if (!tag) return '';

                // 收集关键属性
                const attrs = [];
                for (const attr of ['id', 'class', 'data-testid', 'data-test',
                    'aria-label', 'role', 'type', 'placeholder', 'name', 'href']) {
                    const val = el.getAttribute(attr);
                    if (val) attrs.push(`${attr}="${val.substring(0, 60)}"`);
                }

                // 文本内容
                let text = '';
                for (const child of el.childNodes) {
                    if (child.nodeType === 3) {  // Text node
                        text += child.textContent.trim();
                    }
                }
                text = text.substring(0, 100).trim();

                const indent = '  '.repeat(depth);
                let result = `${indent}<${tag}${attrs.length ? ' ' + attrs.join(' ') : ''}>`;
                if (text) result += text + '</' + tag + '>';
                result += '\\n';

                // 递归子元素
                if (el.children.length < 20) {
                    for (const child of el.children) {
                        result += getSimplifiedHTML(child, depth + 1);
                    }
                }
                return result;
            }

            // 只遍历交互元素
            let result = '';
            for (const sel of interactiveSelectors) {
                try {
                    const els = document.querySelectorAll(sel);
                    for (const el of els) {
                        // 跳过不可见元素
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 && rect.height === 0) continue;
                        result += getSimplifiedHTML(el);
                    }
                } catch(e) {}
            }

            return result.substring(0, 6000);
        }""")
        return snapshot or ""
    except Exception:
        return ""