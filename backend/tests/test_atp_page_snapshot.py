"""页面感知脚本生成（M2-6）单元测试：纯函数层（快照格式化 / 导航链接筛选 / 凭证拾取）。

真实浏览器链路（登录表单识别 → 自动登录 → 跟踪导航页）已在本地迷你站点上人工验证过
（入口登录页 → GET /home.html?user=admin → 抓到控制台 + 订单管理页）；pytest 内不启
chromium，流水线集成与降级行为见 test_atp_m2_2.py 的 M2-6 两项。
"""
from __future__ import annotations


# ---------- format_page_context ----------

def test_format_page_context_compact_and_informative():
    from backend.aitestpilot.page_snapshot import format_page_context

    snap = {
        "pages": [
            {"title": "用户登录", "url": "http://x.local/login",
             "inputs": [{"type": "text", "placeholder": "请输入账号", "aria": "", "name": "user"},
                        {"type": "password", "placeholder": "请输入密码", "aria": "", "name": ""}],
             "buttons": ["登录"], "links": []},
            {"title": "控制台", "url": "http://x.local/home",
             "inputs": [], "buttons": ["概览", "舆情"],
             "links": [{"text": "订单管理", "href": "http://x.local/orders"}]},
        ],
        "login_attempted": True, "login_succeeded": True, "error": "",
    }
    ctx = format_page_context(snap)
    assert "自动登录：成功" in ctx
    assert "用户登录" in ctx and "请输入账号" in ctx and "请输入密码" in ctx
    assert "订单管理" in ctx and "http://x.local/orders" in ctx
    # 紧凑：预算内
    assert len(ctx) <= 4000


def test_format_page_context_login_failed_note():
    from backend.aitestpilot.page_snapshot import format_page_context

    snap = {"pages": [{"title": "登录", "url": "http://x/", "inputs": [], "buttons": [], "links": []}],
            "login_attempted": True, "login_succeeded": False, "error": ""}
    ctx = format_page_context(snap)
    # 登录失败必须显式告诉 AI「不要假设已登录」
    assert "不要假设已登录" in ctx


def test_format_page_context_empty_or_failed_returns_blank():
    from backend.aitestpilot.page_snapshot import format_page_context

    assert format_page_context(None) == ""
    assert format_page_context({}) == ""
    assert format_page_context({"pages": [], "error": ""}) == ""
    assert format_page_context({"pages": [{"title": "x"}], "error": "timeout"}) == ""


# ---------- _candidate_links：同源浅路径菜单筛选 ----------

def test_candidate_links_filters_and_caps():
    from backend.aitestpilot.page_snapshot import _candidate_links

    home = {"links": [
        {"text": "订单管理", "href": "http://x.local/orders"},
        {"text": "订单管理", "href": "http://x.local/orders"},          # 重复路径去重
        {"text": "外站", "href": "https://other.local/a"},              # 跨源剔除
        {"text": "锚点", "href": "http://x.local#top"},                 # 纯锚点剔除
        {"text": "首页", "href": "http://x.local"},                     # 与 base 同路径剔除
        {"text": "详情页", "href": "http://x.local/a/b/c/d"},           # 路径过深剔除
        {"text": "一篇很长很长的内容标题超出菜单长度限制的文章", "href": "http://x.local/posts"},  # 长文本剔除
        {"text": "报表", "href": "http://x.local/reports"},
        {"text": "设置", "href": "http://x.local/settings"},
        {"text": "超出截断", "href": "http://x.local/extra"},
    ]}
    base = "http://x.local"
    out = _candidate_links(home, base, max_pages=3)
    assert out == ["http://x.local/orders", "http://x.local/reports",
                   "http://x.local/settings"]


def test_candidate_links_keeps_subpath_base():
    """base_url 带子路径（/v2/app/）时，同子路径下的链接仍然有效。"""
    from backend.aitestpilot.page_snapshot import _candidate_links

    home = {"links": [{"text": "订单", "href": "http://x.local/v2/app/orders"}]}
    out = _candidate_links(home, "http://x.local/v2/app/", max_pages=8)
    assert out == ["http://x.local/v2/app/orders"]


# ---------- _pick_credential：凭证键名宽容匹配 ----------

def test_pick_credential_key_variants():
    from backend.aitestpilot.page_snapshot import _PASSWORD_KEYS, _USERNAME_KEYS, _pick_credential

    assert _pick_credential({"username": "admin", "password": "s3cret"}, _USERNAME_KEYS) == "admin"
    assert _pick_credential({"account": "ops", "pwd": "x"}, _USERNAME_KEYS) == "ops"
    assert _pick_credential({"账号": "cn", "密码": "y"}, _USERNAME_KEYS) == "cn"
    assert _pick_credential({"password": "s3cret"}, _PASSWORD_KEYS) == "s3cret"
    assert _pick_credential({"pwd": "z"}, _PASSWORD_KEYS) == "z"
    assert _pick_credential({}, _USERNAME_KEYS) == ""
    assert _pick_credential({"username": "  "}, _USERNAME_KEYS) == ""  # 空白视同缺失