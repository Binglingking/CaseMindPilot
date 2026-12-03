"""bug单#23：模型不支持图片输入时，网关生硬报错翻译为可操作的中文提示。

覆盖三条错误出口：
  - chat()     HTTP >= 400（截图中的 SiliconFlow 404 形态）
  - chat()     HTTP 200 但 body 为 {"error": {...}}（网关 200 包错误）
  - chat_stream() HTTP >= 400
并验证：其他 4xx 不被误翻译；正则对常见变体命中、对无关消息不误伤。
"""
from __future__ import annotations

import json

import pytest

from backend.core import llm
from backend.core.llm import LLMConfig, chat, chat_stream

CFG = LLMConfig(base_url="https://gw.example/v1", api_key="sk-test", model="z-ai/glm-5.3")

IMAGE_404_BODY = json.dumps({
    "error": {"message": "No endpoints found that support image input", "code": 404}
})


class FakeResponse:
    def __init__(self, status_code=404, text="", lines=None):
        self.status_code = status_code
        self.text = text
        self._text = text
        self._lines = lines or []
        self.headers = {"content-type": "application/json"}

    def read(self):
        return self._text.encode("utf-8")

    def iter_lines(self):
        return iter(self._lines)


class FakeClient:
    """按构造参数返回固定响应的 httpx.Client 替身。"""

    response: FakeResponse

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, *a, **kw):
        return self.response

    def stream(self, *a, **kw):
        return self._StreamCtx(self.response)

    class _StreamCtx:
        def __init__(self, response):
            self.response = response

        def __enter__(self):
            return self.response

        def __exit__(self, *a):
            return False


@pytest.fixture
def fake_http(monkeypatch):
    def _install(response):
        FakeClient.response = response
        monkeypatch.setattr(llm.httpx, "Client", FakeClient)
    return _install


def test_chat_http_404_image_input_translated(fake_http):
    """截图形况：HTTP 404 + No endpoints found that support image input。"""
    fake_http(FakeResponse(404, IMAGE_404_BODY))
    with pytest.raises(RuntimeError) as ei:
        chat([{"role": "user", "content": "hi"}], CFG)
    msg = str(ei.value)
    assert "不支持图片输入" in msg
    assert "z-ai/glm-5.3" in msg          # 报出模型名
    assert "HTTP 404" not in msg           # 不再是生硬的网关报错
    assert "LLM 调用失败" not in msg


def test_chat_200_error_payload_image_input_translated(fake_http):
    """网关以 200 包 {"error":{...}} 时同样翻译。"""
    fake_http(FakeResponse(200, IMAGE_404_BODY))
    with pytest.raises(RuntimeError) as ei:
        chat([{"role": "user", "content": "hi"}], CFG)
    assert "不支持图片输入" in str(ei.value)


def test_chat_other_404_not_translated(fake_http):
    """无关 4xx 保持原文，不被误翻译。"""
    body = json.dumps({"error": {"message": "No endpoints found for model foo", "code": 404}})
    fake_http(FakeResponse(404, body))
    with pytest.raises(RuntimeError) as ei:
        chat([{"role": "user", "content": "hi"}], CFG)
    assert "LLM 调用失败 [HTTP 404]" in str(ei.value)
    assert "不支持图片输入" not in str(ei.value)


def test_chat_stream_image_input_translated(fake_http):
    """流式出口：404 + 图片不支持 → error 事件为友好提示。"""
    fake_http(FakeResponse(404, IMAGE_404_BODY))
    events = list(chat_stream([{"role": "user", "content": "hi"}], CFG))
    assert events and events[0][0] == "error"
    msg = events[0][1]
    assert "不支持图片输入" in msg
    assert "z-ai/glm-5.3" in msg
    assert "LLM 调用失败" not in msg


def test_chat_stream_other_400_not_translated(fake_http):
    fake_http(FakeResponse(400, "bad request"))
    events = list(chat_stream([{"role": "user", "content": "hi"}], CFG))
    assert events[0] == ("error", "LLM 调用失败 [HTTP 400]：bad request")


@pytest.mark.parametrize("snippet", [
    "No endpoints found that support image input",
    "image input is not supported by this model",
    "This model does not support image input",
    "model doesn't support vision",
])
def test_regex_matches_variants(snippet):
    assert llm._IMAGE_INPUT_UNSUPPORTED_RE.search(snippet)


@pytest.mark.parametrize("snippet", [
    "No endpoints found for model foo",
    "No endpoints found that support image output",
    "rate limit exceeded",
    "model not found",
])
def test_regex_ignores_unrelated(snippet):
    assert not llm._IMAGE_INPUT_UNSUPPORTED_RE.search(snippet)


# ---------- bug单#29：图片识别模型自动兜底切换 ----------

class SequencedClient(FakeClient):
    """按调用次序依次返回响应的 httpx.Client 替身（首次兜底重试场景）。"""

    responses: list = []

    def __init__(self, *a, **kw):
        pass

    def post(self, *a, **kw):
        return SequencedClient.responses.pop(0)

    def stream(self, *a, **kw):
        return FakeClient._StreamCtx(SequencedClient.responses.pop(0))


@pytest.fixture
def fake_seq_http(monkeypatch):
    def _install(responses):
        SequencedClient.responses = list(responses)
        monkeypatch.setattr(llm.httpx, "Client", SequencedClient)
    return _install


def _install_image_model(monkeypatch, model):
    """patch 间接层 _load_image_model，模拟设置页已配置/未配置图片识别模型。"""
    monkeypatch.setattr(llm, "_load_image_model", lambda: model)


_OK_BODY = json.dumps({
    "choices": [{"message": {"content": "图片里是一个登录页面"}}]
})


def test_chat_fallback_success_sequenced(fake_seq_http, monkeypatch):
    """有序假客户端：首调 404 图片错误、次调 200 正常体，验证重试路径与 info 出参。"""
    fake_seq_http([FakeResponse(404, IMAGE_404_BODY), FakeResponse(200, _OK_BODY)])
    _install_image_model(monkeypatch, "qwen/qwen-vl")
    info: dict = {}
    assert chat([{"role": "user", "content": "hi"}], CFG, info=info) == "图片里是一个登录页面"
    assert info["image_fallback_model"] == "qwen/qwen-vl"


def test_chat_no_fallback_configured_keeps_23_message(fake_http, monkeypatch):
    """未配置图片识别模型：维持 bug单#23 原文案。"""
    fake_http(FakeResponse(404, IMAGE_404_BODY))
    _install_image_model(monkeypatch, "")
    with pytest.raises(RuntimeError) as ei:
        chat([{"role": "user", "content": "hi"}], CFG)
    assert "不支持图片输入" in str(ei.value)
    assert "z-ai/glm-5.3" in str(ei.value)


def test_chat_fallback_same_model_no_retry(fake_http, monkeypatch):
    """兜底模型与当前模型同名：视为未配置，不发起必败重试（只发一次请求）。"""
    calls = []

    class CountingClient(FakeClient):
        def post(self, *a, **kw):
            calls.append(1)
            return self.response

    monkeypatch.setattr(llm.httpx, "Client", CountingClient)
    CountingClient.response = FakeResponse(404, IMAGE_404_BODY)
    _install_image_model(monkeypatch, "z-ai/glm-5.3")
    with pytest.raises(RuntimeError, match="不支持图片输入"):
        chat([{"role": "user", "content": "hi"}], CFG)
    assert len(calls) == 1


def test_chat_fallback_model_also_fails_reports_fallback_model(fake_seq_http, monkeypatch):
    """兜底模型也不支持图片：按 #23 文案报兜底模型名。"""
    fake_seq_http([
        FakeResponse(404, IMAGE_404_BODY),
        FakeResponse(404, IMAGE_404_BODY),
    ])
    _install_image_model(monkeypatch, "qwen/qwen-vl")
    with pytest.raises(RuntimeError) as ei:
        chat([{"role": "user", "content": "hi"}], CFG)
    msg = str(ei.value)
    assert "不支持图片输入" in msg
    assert "qwen/qwen-vl" in msg
    assert "LLM 调用失败" not in msg


def test_chat_unrelated_400_no_fallback(fake_http, monkeypatch):
    """无关 4xx 不触发兜底（不读配置、不重试）。"""
    body = json.dumps({"error": {"message": "No endpoints found for model foo", "code": 404}})
    fake_http(FakeResponse(404, body))
    _install_image_model(monkeypatch, "qwen/qwen-vl")
    with pytest.raises(RuntimeError, match="LLM 调用失败"):
        chat([{"role": "user", "content": "hi"}], CFG)


def test_chat_stream_fallback_notice_and_answer(fake_seq_http, monkeypatch):
    """流式：notice 事件先于兜底模型的正文 chunk。"""
    fake_seq_http([
        FakeResponse(404, IMAGE_404_BODY),
        FakeResponse(200, "", lines=[
            'data: {"choices":[{"delta":{"content":"你好"}}]}',
            "data: [DONE]",
        ]),
    ])
    _install_image_model(monkeypatch, "qwen/qwen-vl")
    events = list(chat_stream([{"role": "user", "content": "hi"}], CFG))
    assert events[0] == ("notice", "已自动切换图片识别模型：qwen/qwen-vl")
    assert ("answer", "你好") in events
    assert events[-1] == ("done", "")


def test_chat_stream_no_fallback_keeps_23_message(fake_http, monkeypatch):
    fake_http(FakeResponse(404, IMAGE_404_BODY))
    _install_image_model(monkeypatch, "")
    events = list(chat_stream([{"role": "user", "content": "hi"}], CFG))
    assert events and events[0][0] == "error"
    assert "不支持图片输入" in events[0][1]


def test_chat_stream_fallback_model_also_fails(fake_seq_http, monkeypatch):
    fake_seq_http([FakeResponse(404, IMAGE_404_BODY), FakeResponse(404, IMAGE_404_BODY)])
    _install_image_model(monkeypatch, "qwen/qwen-vl")
    events = list(chat_stream([{"role": "user", "content": "hi"}], CFG))
    assert events[0][0] == "notice"
    assert events[-1] == ("error", llm._image_unsupported_error("qwen/qwen-vl"))


def test_image_fallback_notices_helper():
    assert llm.image_fallback_notices(None) == []
    assert llm.image_fallback_notices({}) == []
    assert llm.image_fallback_notices({"image_fallback_model": "qwen/qwen-vl"}) == [
        "已自动切换图片识别模型：qwen/qwen-vl",
    ]


def test_image_model_settings_roundtrip(tmp_settings):
    """设置接口：GET 默认空 → PUT 保存 → GET 回读 → PUT 空串清空。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import routes_settings

    app = FastAPI()
    app.include_router(routes_settings.router, prefix="/api/settings")
    client = TestClient(app)

    r = client.get("/api/settings/image-model")
    assert r.status_code == 200
    assert r.json() == {"model": ""}

    r = client.put("/api/settings/image-model", json={"model": "  qwen/qwen-vl "})
    assert r.status_code == 200
    assert r.json() == {"model": "qwen/qwen-vl"}
    assert routes_settings.get_image_model() == "qwen/qwen-vl"

    r = client.put("/api/settings/image-model", json={"model": ""})
    assert r.status_code == 200
    assert r.json() == {"model": ""}
    assert routes_settings.get_image_model() == ""
