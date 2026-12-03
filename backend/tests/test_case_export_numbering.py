"""bug单#13：下载用例时前置条件/预期结果自动加序号和分行。

覆盖 md_case_utils 的拆分核心与 excel_service 各导出路径（含批次合并、团队模板）。
"""
import io

from openpyxl import load_workbook

from backend.services.excel_service import _excel_from_cases, _split_numbered
from backend.services.md_case_utils import (
    cases_to_md,
    format_numbered_multiline,
    split_numbered,
    split_numbered_items,
)


def test_split_numbered_items_basic():
    assert split_numbered_items("1.已登录 2.进入首页 3.点击下单") == [
        "已登录", "进入首页", "点击下单",
    ]
    # 无空格
    assert split_numbered_items("1.已登录2.进入首页") == ["已登录", "进入首页"]
    # 中文顿号
    assert split_numbered_items("1、已登录 2、进入首页") == ["已登录", "进入首页"]


def test_split_numbered_items_not_confused_by_decimals():
    # 小数/版本号不误切（宁可保持一条，也不把 1.5 拆开）
    assert split_numbered_items("等待1.5秒") == ["等待1.5秒"]
    assert split_numbered_items("检查版本号2.0是否正确") == ["检查版本号2.0是否正确"]
    assert split_numbered_items("等待1.5秒 2.进入首页") == ["等待1.5秒 2.进入首页"]


def test_split_numbered_items_fallback_separators():
    # 无编号文本：分号/换行拆分（后续由调用方加序号）
    assert split_numbered_items("已登录；已进入首页") == ["已登录", "已进入首页"]
    assert split_numbered_items("已登录") == ["已登录"]
    assert split_numbered_items("") == []


def test_split_numbered_multiline():
    assert split_numbered("1.已登录 2.进入首页") == "1. 已登录\n2. 进入首页"
    # 无编号多段文本自动补序号
    assert split_numbered("已登录；已进入首页") == "1. 已登录\n2. 已进入首页"
    # 单条不加序号
    assert split_numbered("已登录") == "已登录"


def test_format_numbered_multiline_list():
    assert format_numbered_multiline(["已登录", "2.进入首页"]) == "1. 已登录\n2. 进入首页"
    assert format_numbered_multiline(["已登录"]) == "已登录"


def test_split_numbered_passthrough_numbered_lines():
    text = "1. 打开页面\n2. 等待1.5秒\n3. 校验结果"
    assert split_numbered(text) == "1. 打开页面\n2. 等待1.5秒\n3. 校验结果"


def _read_xlsx(buf: bytes):
    wb = load_workbook(io.BytesIO(buf))
    return wb.active


def test_excel_from_cases_legacy_expected_from_steps():
    """LegacyCase 形态（预期挂在步骤上）导出 Excel 时预期结果列不再为空。"""
    cases = [{
        "name": "登录成功",
        "module": "登录",
        "preconditions": "1.已注册账号2.已打开登录页",
        "steps": [
            {"index": 1, "action": "输入正确账号密码", "expected": "输入框回显正常"},
            {"index": 2, "action": "点击登录", "expected": "跳转首页"},
        ],
    }]
    ws = _read_xlsx(_excel_from_cases(cases))
    headers = [c.value for c in ws[1]]
    pre_col = headers.index("前置条件") + 1
    exp_col = headers.index("预期结果") + 1
    pre_val = ws.cell(row=2, column=pre_col).value
    exp_val = ws.cell(row=2, column=exp_col).value
    assert pre_val == "1. 已注册账号\n2. 已打开登录页"
    assert exp_val == "1. 输入框回显正常\n2. 跳转首页"


def test_excel_from_cases_decimal_step_not_misnumbered():
    """步骤文本含小数时，序号列不受干扰（等待1.5秒仍是一条步骤的正文）。"""
    cases = [{
        "name": "等待校验",
        "preconditions": "已登录",
        "steps": [
            {"step": 1, "action": "点击开始", "data": ""},
            {"step": 2, "action": "等待1.5秒后观察", "data": ""},
        ],
        "expected": "页面无报错",
    }]
    ws = _read_xlsx(_excel_from_cases(cases))
    headers = [c.value for c in ws[1]]
    step_col = headers.index("步骤") + 1
    val = ws.cell(row=2, column=step_col).value
    assert "1. 点击开始" in val
    assert "2. 等待1.5秒后观察" in val


def test_cases_to_md_legacy_expected_fallback():
    cases = [{
        "name": "下单",
        "preconditions": "已登录",
        "steps": [
            {"index": 1, "action": "加入购物车", "expected": "购物车数量+1"},
            {"index": 2, "action": "结算", "expected": "生成订单"},
        ],
    }]
    md = cases_to_md(cases)
    row = [ln for ln in md.split("\n") if ln.startswith("| 1 |")][0]
    # 预期结果列包含逐步预期（MD 表格内以空格+序号连接）
    assert "1.购物车数量+1" in row
    assert "2.生成订单" in row
