"""结构化步骤（recipe）的解析、校验与元素库接地。

三种来源共用同一份步骤模型（存在 ``test_cases.exec_steps_json``）：
  - 录制：``steps_from_codegen()`` 把 Playwright codegen 的 Python 产物解析为步骤；
  - 编排：``bind_steps_to_library()`` 把步骤里的元素**接地**到元素库
    （只允许引用元素库里真实存在的元素，禁止自由生成选择器）；
  - 执行：``flow_runtime.run_flow()`` 按动作目录确定性执行（无中间脚本产物）。

步骤模型：
    {
      "step_no": 1,
      "action": "click|input_text|assert_contains_text|execute_api|...",  # 见 action_catalog
      "element": {"stable_key": "...", "selector": "...", "name": "..."},  # 元素动作必填
      "value": "...",        # 动作参数
      "expected": "...",     # 断言期望值
      "description": "..."   # 人工可读说明（编排界面展示）
    }
"""
from __future__ import annotations

import ast
import json
import re
from typing import Any

# 可执行的步骤动作（编译器的白名单——不在白名单内的动作一律拒绝）
STEP_ACTIONS = {
    "goto", "click", "fill", "select_option", "check", "uncheck",
    "press", "hover", "expect_visible", "expect_text", "expect_url", "wait",
}
# 必须携带元素引用的动作
ELEMENT_ACTIONS = {
    "click", "fill", "select_option", "check", "uncheck", "press", "hover",
    "expect_visible", "expect_text",
}
from backend.aitestpilot.action_catalog import ACTION_CATALOG
ELEMENT_ACTIONS.update(action for action, spec in ACTION_CATALOG.items() if spec["requires_element"])
# 需要 value 的动作
VALUE_ACTIONS = {"goto", "fill", "select_option", "press", "wait"}

# codegen 定位方法 → 轨迹表达式方法名（与 selector_fingerprint.parse_trace_target 同口径）
_LOCATE_METHODS = {
    "locator", "get_by_role", "get_by_text", "get_by_label", "get_by_placeholder",
    "get_by_alt_text", "get_by_title", "get_by_test_id", "frame_locator",
}
# Locator 动作方法 → 步骤动作
_LOCATOR_ACTIONS = {
    "click": "click", "dblclick": "click", "fill": "fill",
    "press_sequentially": "fill", "type": "fill",
    "select_option": "select_option", "check": "check", "uncheck": "uncheck",
    "press": "press", "hover": "hover", "tap": "click",
}
# 页面级动作方法 → 步骤动作
_PAGE_ACTIONS = {
    "goto": "goto", "reload": "goto", "go_back": "goto", "go_forward": "goto",
    "click": "click", "fill": "fill", "hover": "hover",
}
# expect 断言方法 → 步骤动作
_EXPECT_METHODS = {
    "to_be_visible": "expect_visible", "to_be_hidden": "expect_visible",
    "to_have_text": "expect_text", "to_contain_text": "expect_text",
    "to_have_value": "expect_text", "to_have_url": "expect_url",
}


def selector_expression(call: ast.Call) -> str:
    """把 codegen 的定位调用还原为轨迹表达式（如 get_by_placeholder('账号')）。"""
    name = getattr(call.func, "attr", None)
    if name not in _LOCATE_METHODS:
        return ""
    parts: list[str] = []
    for arg in call.args:
        parts.append(repr(_literal(arg)))
    for kw in call.keywords:
        parts.append(f"{kw.arg}={_literal(kw.value)!r}")
    return f"{name}({', '.join(parts)})"


def _literal(node: ast.AST) -> Any:
    """安全取字面量（ast.literal_eval）；非常量返回其源码片段。"""
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001 - 非常量参数按源码文本兜底
        try:
            return ast.unparse(node)
        except Exception:  # noqa: BLE001
            return ""


def _chain_methods(expr: ast.AST) -> list[str]:
    """收集调用链上的方法名，**含根对象名**（``page.locator('x').fill('y')`` → ``['page','locator','fill']``）。

    根对象名必须保留：页面级动作（goto/click）与 Locator 动作要靠它区分。
    """
    names: list[str] = []
    node = expr
    while isinstance(node, ast.Call):
        func = node.func
        name = getattr(func, "attr", None)
        if name:
            names.append(name)
            node = func.value
        else:
            # 到达链根（page / expect / 名字）
            root = getattr(func, "id", None)
            if root:
                names.append(root)
            node = None
            break
    # 链根是普通 Name（如 page）：属性链走完后 node 落到 Name 上，需补记
    if isinstance(node, ast.Name) and node.id not in names:
        names.append(node.id)
    return list(reversed(names))


def _find_action_call(node: ast.AST) -> ast.Call | None:
    """找到表达式里最外层的动作调用（含 expect(...) 形式）。"""
    if isinstance(node, ast.Expr):
        node = node.value
    return node if isinstance(node, ast.Call) else None


def steps_from_codegen(code: str) -> list[dict[str, Any]]:
    """把 Playwright codegen 的 Python 产物解析为结构化步骤。

    只识别顶层语句里的页面动作；无法识别的语句跳过（录制尽力而为，不抛错）。
    """
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return []

    steps: list[dict[str, Any]] = []
    step_no = 0
    for node in _iter_action_statements(tree):
        call = _find_action_call(node)
        if call is None:
            continue
        names = _chain_methods(call)
        if not names:
            continue

        step: dict[str, Any] | None = None
        # expect(page.locator("x")).to_be_visible()
        if "expect" in names:
            step = _expect_step(names, call)
        elif names[-1] in _LOCATOR_ACTIONS:
            step = _locator_step(names, call)
        elif names[-1] in _PAGE_ACTIONS:
            step = _page_step(names, call)

        if not step:
            continue
        step_no += 1
        step["step_no"] = step_no
        steps.append(step)
    return steps


def _iter_action_statements(tree: ast.AST):
    """按源码顺序遍历所有动作语句（含函数体内的）——codegen 产物把动作写在
    ``def test_xxx(page):`` 里，只看模块级 body 会一条都解析不到。"""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from node.body


def _expect_step(names: list[str], call: ast.Call) -> dict[str, Any] | None:
    if len(names) < 2:
        return None
    action = _EXPECT_METHODS.get(names[-1])
    if not action:
        return None
    # 被断言的目标：expect(page.get_by_text("x")).to_be_visible() —— 定位调用嵌在
    # 内层 expect(...) 里；它既可能出现在本调用的位置参数，也可能在 func.value
    # （链式断言 to_be_visible 没有参数，内层挂在被调对象上）。
    element_expr = ""
    roots = list(call.args) + ([call.func.value] if isinstance(call.func, ast.Attribute) else [])
    for root in roots:
        for node in ast.walk(root):
            if isinstance(node, ast.Call):
                expr = selector_expression(node)
                if expr:
                    element_expr = expr
                    break
        if element_expr:
            break
    expected = ""
    if call.args:
        expected = _literal(call.args[-1])
    if action == "expect_url":
        return {"action": action, "expected": str(expected or ""),
                "description": f"断言 URL 为 {expected}"}
    return {
        "action": action,
        "element": {"selector": element_expr, "stable_key": "", "name": ""},
        "expected": str(expected or ""),
        "description": f"断言元素{action == 'expect_text' and '文本为 ' + str(expected) or '可见'}",
    }


def _locator_step(names: list[str], call: ast.Call) -> dict[str, Any] | None:
    action = _LOCATOR_ACTIONS.get(names[-1])
    if not action:
        return None
    # 定位表达式来自链上第一个定位调用
    element_expr = ""
    for node in ast.walk(call):
        if isinstance(node, ast.Call) and selector_expression(node):
            element_expr = selector_expression(node)
            break
    value = _literal(call.args[0]) if call.args else ""
    step: dict[str, Any] = {
        "action": action,
        "element": {"selector": element_expr, "stable_key": "", "name": ""},
        "description": f"{action} {element_expr}".strip(),
    }
    if action in VALUE_ACTIONS and value not in ("", None):
        step["value"] = str(value)
    return step


def _page_step(names: list[str], call: ast.Call) -> dict[str, Any] | None:
    top = names[0]
    if top == "page":
        action = _PAGE_ACTIONS.get(names[-1])
        if not action:
            return None
        value = _literal(call.args[0]) if call.args else ""
        # page.click("sel") 形式：value 是选择器，不是动作参数
        if names[-1] in ("click", "fill", "hover") and value:
            return {"action": action,
                    "element": {"selector": f"locator({value!r})", "stable_key": "", "name": ""},
                    "value": str(_literal(call.args[1]) if len(call.args) > 1 else "") if action == "fill" else "",
                    "description": f"{action} {value}"}
        return {"action": action, "value": str(value or ""),
                "description": f"{action} {value}".strip()}
    return None


# ---------- 接地：把步骤元素绑定到元素库 ----------

def normalize_selector(text: str) -> str:
    """选择器指纹归一化：去引号差异/空白，用于宽松匹配元素库。"""
    return (text or "").strip().replace('"', "'").replace(" ", "")


# 选择器/定位表达式 → 语义令牌。同一元素在「codegen 表达式」与「元素库候选」
# 两种写法下要能对上（get_by_test_id('x') ↔ [data-testid="x"]），
# 因此两侧都抽取属性令牌再比对，而不是做字符串比较。
_TOKEN_PATTERNS: tuple[tuple[str, str], ...] = (
    ("testid", r"""(?:get_by_test_id\(\s*|data-test-?id\s*=\s*)["']([^"']+)["']"""),
    ("placeholder", r"""(?:get_by_placeholder\(\s*|placeholder\s*=\s*)["']([^"']+)["']"""),
    ("label", r"""(?:get_by_label\(\s*|aria-label\s*=\s*)["']([^"']+)["']"""),
    ("text", r"""(?:get_by_text\(\s*|text\s*=\s*)["']([^"']+)["']"""),
    ("name", r"""\bname\s*=\s*["']([^"']+)["']"""),
    ("id", r"""#([A-Za-z_][\w-]*)"""),
)
# get_by_role("button", name="登录") —— role + 可访问名
_ROLE_RE = re.compile(r"""get_by_role\(\s*["']([^"']+)["'](?:\s*,\s*name\s*=\s*["']([^"']+)["'])?""")


def selector_tokens(text: str) -> set[tuple[str, str]]:
    """从定位表达式或选择器里抽取 ``(属性, 值)`` 令牌集合，用于跨写法匹配。"""
    raw = (text or "").strip()
    if not raw:
        return set()
    tokens: set[tuple[str, str]] = set()
    for kind, pattern in _TOKEN_PATTERNS:
        for value in re.findall(pattern, raw):
            value = value.strip()
            if value:
                tokens.add((kind, value))
    for role, name in _ROLE_RE.findall(raw):
        if role:
            tokens.add(("role", role.strip()))
        if name:
            tokens.add(("rolename", name.strip()))
    return tokens


def bind_steps_to_library(
    steps: list[dict[str, Any]], elements: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """把步骤里的元素引用接地到元素库。

    ``elements`` 是元素库条目（每项含 stable_key / primary_selector / candidates）。
    匹配顺序：先按选择器精确/归一化命中，再按 stable_key，最后按名称文本。
    未命中的元素动作**保留但标记 unbound**，由编排界面提示人工确认——
    绝不自动编造选择器（红线 3）。
    """
    index: list[tuple[str, dict[str, Any]]] = []
    for el in elements:
        selectors = [str(el.get("primary_selector") or "")]
        for cand in el.get("candidates") or []:
            if isinstance(cand, dict):
                selectors.append(str(cand.get("selector") or ""))
        for sel in selectors:
            if sel:
                index.append((normalize_selector(sel), el))

    warnings: list[str] = []
    bound: list[dict[str, Any]] = []
    for step in steps:
        step = dict(step)
        # 非元素动作（goto/wait 等）不参与接地：它们没有元素语义，
        # 硬匹配会把 URL 文本误绑到同名字段上。
        if step.get("action") not in ELEMENT_ACTIONS:
            if isinstance(step.get("element"), dict) and step["element"]:
                step.pop("element", None)
            bound.append(step)
            continue
        element = dict(step.get("element") or {})
        raw = str(element.get("selector") or element.get("stable_key") or "")
        match = _match_element(raw, element, index, elements)
        if match:
            element.pop("unbound", None)
            element["stable_key"] = match.get("stable_key") or element.get("stable_key") or ""
            element["selector"] = match.get("primary_selector") or element.get("selector") or ""
            element["name"] = match.get("name") or element.get("name") or ""
            element["page_url"] = match.get("page_url") or ""
            element["element_id"] = match.get("id") or ""
        elif step.get("action") in ELEMENT_ACTIONS:
            element["unbound"] = True
            warnings.append(
                f"第 {step.get('step_no')} 步的元素（{raw or '空'}）不在元素库中，需人工选择或补录。"
            )
        if element:
            step["element"] = element
        bound.append(step)
    return bound, warnings


def _match_element(raw: str, element: dict[str, Any], index, elements) -> dict[str, Any] | None:
    page_url = str(element.get("page_url") or "")
    if page_url:
        elements = [item for item in elements if str(item.get("page_url") or "") == page_url]
        index = [(selector, item) for selector, item in index if str(item.get("page_url") or "") == page_url]
    if not raw:
        raw = ""
    target = normalize_selector(raw)
    for norm, el in index:
        if norm == target:
            return el
    # 退化匹配：定位方法 + 实参（忽略引号），覆盖 codegen 与元素库候选的措辞差异
    for norm, el in index:
        if norm and (norm in target or target in norm):
            return el
    # 语义令牌匹配：同一元素的不同写法（get_by_test_id('x') ↔ [data-testid="x"]，
    # get_by_placeholder('账号') ↔ input[name="username"] 上的 placeholder 候选）
    tokens = selector_tokens(raw)
    if tokens:
        best: tuple[int, dict[str, Any]] | None = None
        for el in elements:
            el_tokens: set[tuple[str, str]] = set()
            for candidate in [el.get("primary_selector"), *(
                c.get("selector") for c in (el.get("candidates") or [])
                if isinstance(c, dict)
            )]:
                el_tokens |= selector_tokens(str(candidate or ""))
            overlap = tokens & el_tokens
            if overlap and (best is None or len(overlap) > best[0]):
                best = (len(overlap), el)
        if best:
            return best[1]
    stable = str(element.get("stable_key") or "")
    if stable:
        for el in elements:
            if str(el.get("stable_key") or "") == stable:
                return el
    return None


# ---------- 编译：步骤 → 确定性 Playwright 脚本 ----------

def validate_steps(steps: Any) -> list[dict[str, Any]]:
    """校验并归一化步骤列表；非法时抛 ValueError（调用方转 400）。"""
    if not isinstance(steps, list):
        raise ValueError("steps 必须是数组")
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(steps, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {i} 个步骤不是对象")
        action = str(raw.get("action") or "").strip()
        from backend.aitestpilot.action_catalog import ACTION_CATALOG, validate_action
        if action not in STEP_ACTIONS and action not in ACTION_CATALOG:
            raise ValueError(f"第 {i} 个步骤动作非法：{action!r}")
        if action in ACTION_CATALOG and action not in STEP_ACTIONS:
            step = dict(raw)
            step["step_no"] = i
            if not isinstance(step.get("element"), dict) and step.get("stable_key"):
                step["element"] = {"stable_key": str(step["stable_key"])}
            validate_action(step)
            out.append(step)
            continue
        step: dict[str, Any] = {"step_no": int(raw.get("step_no") or i), "action": action}
        element = raw.get("element")
        # 自然语言草稿的简写形式：顶层 stable_key（LLM 只允许引用元素库键）
        if not isinstance(element, dict) and raw.get("stable_key"):
            element = {"stable_key": str(raw["stable_key"])}
        if action in ELEMENT_ACTIONS:
            if not isinstance(element, dict):
                raise ValueError(f"第 {i} 步（{action}）缺少元素引用")
            selector = str(element.get("selector") or "").strip()
            stable_key = str(element.get("stable_key") or "").strip()
            if not selector and not stable_key:
                raise ValueError(f"第 {i} 步（{action}）缺少元素选择器或元素库稳定键")
            step["element"] = {
                "stable_key": stable_key,
                "selector": selector,
                "name": str(element.get("name") or ""),
            }
            # 保留接地标记：未接地的步骤必须在编译期被拦下（红线 3）
            if element.get("unbound"):
                step["element"]["unbound"] = True
        elif isinstance(element, dict):
            step["element"] = element
        if action in VALUE_ACTIONS:
            if raw.get("value") in (None, ""):
                raise ValueError(f"第 {i} 步（{action}）缺少 value")
            step["value"] = str(raw.get("value"))
        elif raw.get("value") not in (None, ""):
            step["value"] = str(raw.get("value"))
        if action in ("expect_text", "expect_url") and raw.get("expected") in (None, ""):
            raise ValueError(f"第 {i} 步（{action}）缺少 expected")
        if raw.get("expected") not in (None, ""):
            step["expected"] = str(raw.get("expected"))
        if raw.get("description"):
            step["description"] = str(raw.get("description"))
        out.append(step)
    if not out:
        raise ValueError("步骤列表为空")
    return out


def steps_summary(steps: list[dict[str, Any]]) -> list[str]:
    """给编排界面/AI 草稿用的可读步骤说明。"""
    out: list[str] = []
    for step in steps:
        element = step.get("element") or {}
        target = element.get("name") or element.get("stable_key") or element.get("selector") or ""
        desc = step.get("description") or f"{step.get('action')} {target}".strip()
        out.append(f"{step.get('step_no')}. {desc}")
    return out
