"""Shared contract for the recorder, flow editor and deterministic runner."""
from __future__ import annotations

from typing import Any


_GROUPS = {
    "页面与导航": "open wait refresh switch_page close_page close_browser scroll_to_element",
    "鼠标操作": "click double_click right_click hover select_option",
    "输入与变量": "input_text keyboard_input keyboard_shortcut keyboard_down keyboard_up set_variable",
    "断言": "assert_text assert_text_absent assert_contains_text assert_not_contains_text assert_element_exists assert_element_absent assert_console assert_websdk_console assert_email_contains_text",
    "框架与弹窗": "switch_iframe exit_iframe handle_alert",
    "接口与取值": "execute_api execute_db get_element_text",
    "文件操作": "upload_file upload_file_chooser upload_directory_chooser download_file",
    "验证码": "esms_sms_cn esms_email_cn esms_email_global slider_captcha",
}
_LABELS = (
    "打开|等待|刷新页面|切换页面|关闭页面|关闭浏览器|滚动到元素|"
    "点击|双击|右击|悬停|选择|输入|键盘输入|键盘快捷键|键盘按下|键盘松开|设置变量|"
    "断言文本|断言文本不存在|断言包含文本|断言不包含文本|断言元素存在|断言元素不存在|"
    "断言控制台|断言WebSDK控制台|断言邮件包含文本|切换到iframe|退出iframe|alert弹窗|"
    "执行API|执行DB|获取元素文本|上传文件|上传文件选择器|上传目录选择器|下载文件|"
    "获取国内ESMS短信验证码|获取国内ESMS邮箱验证码|获取海外ESMS邮箱验证码|滑动验证码"
).split("|")
_ELEMENT = set("scroll_to_element click double_click right_click hover select_option input_text assert_contains_text assert_not_contains_text assert_element_exists assert_element_absent get_element_text upload_file upload_file_chooser upload_directory_chooser".split())
_REQUIRED: dict[str, tuple[str, ...]] = {
    **{action: ("value",) for action in "open wait switch_page select_option input_text keyboard_input keyboard_shortcut keyboard_down keyboard_up switch_iframe upload_file upload_file_chooser upload_directory_chooser download_file slider_captcha".split()},
    **{action: ("expected",) for action in "assert_text assert_text_absent assert_contains_text assert_not_contains_text assert_console assert_websdk_console assert_email_contains_text".split()},
    "set_variable": ("name", "value"), "execute_api": ("request",),
    "execute_db": ("sql",), "get_element_text": ("name",),
    "esms_sms_cn": ("name", "query"), "esms_email_cn": ("name", "query"),
    "esms_email_global": ("name", "query"), "handle_alert": ("value",),
}
_OPTIONAL = {"execute_api": ("capture", "expect"),
             "execute_db": ("capture", "expect"),
             "handle_alert": ("prompt",),
             "assert_email_contains_text": ("query",)}
_EXTERNAL = set("assert_email_contains_text esms_sms_cn esms_email_cn esms_email_global slider_captcha".split())
_RECORDED = set("open refresh switch_page close_page close_browser click double_click right_click hover select_option input_text keyboard_shortcut switch_iframe exit_iframe handle_alert upload_file download_file".split())

ACTIONS: list[dict[str, Any]] = []
for category, names in _GROUPS.items():
    for action in names.split():
        ACTIONS.append({"action": action, "label": _LABELS[len(ACTIONS)], "category": category,
                        "requires_element": action in _ELEMENT,
                        "fields": list(_REQUIRED.get(action, ()) + _OPTIONAL.get(action, ())),
                        "required_fields": list(_REQUIRED.get(action, ())),
                        "recordable": action in _RECORDED, "external": action in _EXTERNAL})
ACTION_CATALOG = {item["action"]: item for item in ACTIONS}


def validate_action(step: dict[str, Any]) -> dict[str, Any]:
    action = str(step.get("action") or "")
    spec = ACTION_CATALOG.get(action)
    if spec is None:
        raise ValueError(f"未知动作：{action}")
    element = step.get("element") or {}
    if spec["requires_element"] and not (isinstance(element, dict) and (element.get("selector") or element.get("stable_key"))):
        raise ValueError(f"{action} 缺少元素引用")
    for field in spec["required_fields"]:
        if step.get(field) in (None, ""):
            raise ValueError(f"{action} 缺少 {field}")
    for field in ("request", "capture", "expect", "query"):
        if field in step and step[field] not in (None, "") and not isinstance(step[field], dict):
            raise ValueError(f"{action} 的 {field} 必须是 JSON 对象")
    return step


def catalog_payload() -> dict[str, Any]:
    return {"actions": ACTIONS, "categories": list(_GROUPS), "total": len(ACTIONS)}
