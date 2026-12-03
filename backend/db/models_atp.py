"""AITestPilot 的异步 SQLite ORM 模型。

这个模块与 CaseMind 主库分离，字段命名以 ``routes_aitestpilot.py`` 的
序列化契约为准。JSON 载荷保留为文本，兼容既有前端 API。
"""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import Boolean, Column, Float, Integer, JSON, String, Text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, LONGTEXT
from sqlalchemy.orm import DeclarativeBase

# 会超过 64KB 的 JSON 字段（截图 base64 列表、DOM 快照、HAR 网络日志、
# 生成的完整自动化脚本代码等）在 MySQL 侧升级到 MEDIUMTEXT (16MB)
_MediumText = Text().with_variant(MEDIUMTEXT(), "mysql")
_LongText = Text().with_variant(LONGTEXT(), "mysql")


def _uid() -> str:
    return str(uuid4())


class ATPBase(DeclarativeBase):
    pass


class Settings(ATPBase):
    # Pilot修复清单#5：表名加 atp_ 前缀——旧名 "settings" 与主库不冲突但属 ATP 语义，
    # 统一前缀便于区分；Repository 注册键仍是 "settings"（见 _DB_MODELS）。
    __tablename__ = "atp_settings"

    id = Column(String(64), primary_key=True, default=_uid)
    base_url = Column(String(512), default="http://localhost:11434/v1")
    model = Column(String(128), default="local-demo")
    api_key_ref = Column(String(256), default="${env:OPENAI_API_KEY}")
    enable_real_model = Column(Boolean, default=False)
    request_timeout_seconds = Column(Integer, default=30)
    use_semantic_vision = Column(Boolean, default=False)


class ATPProject(ATPBase):
    # Pilot修复清单#5：主库 models.Project 也叫 "projects"（PK=project 字符串+password_hash），
    # 同库同名不同构谁先建谁生效 → 改名 atp_projects；注册键保持 "projects"。
    __tablename__ = "atp_projects"

    id = Column(String(64), primary_key=True, default=_uid)
    name = Column(String(256), nullable=False)
    description = Column(String(1024), default="")
    base_url = Column(String(512), default="")
    created_at = Column(String(32), default="")
    # ---- M2-1 项目环境配置（URL 一等化）----
    # 关联键是 CaseMind 项目名字符串（前端顶条同步的就是它，不是 uuid）。
    project_name = Column(String(256), default="")
    browser = Column(String(32), default="chromium")
    headless = Column(Boolean, default=True)
    viewport_w = Column(Integer, default=1440)
    viewport_h = Column(Integer, default=900)
    timeout_seconds = Column(Integer, default=30)
    max_retries = Column(Integer, default=1)
    # M2-3（🔴 2026-09-07 已过会）：凭证按用户决定**明文存储**；仅执行时注入 Worker，
    # 不写进 run.env_json（run 详情/回放不落凭证）。
    credentials_json = Column(_MediumText, default="{}")
    login_case_id = Column(String(64), default="")
    updated_at = Column(String(32), default="")


class ApiSpec(ATPBase):
    """M3-1：项目级 API 契约（OpenAPI 3 / Swagger 2）。"""
    __tablename__ = "api_specs"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(512), default="")
    version = Column(String(128), default="")
    spec_format = Column(String(32), default="OPENAPI3")
    source_type = Column(String(32), default="UPLOAD")
    source_url = Column(String(2048), default="")
    raw_content = Column(_MediumText, default="")
    endpoints_json = Column(_MediumText, default="[]")
    endpoint_count = Column(Integer, default=0)
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class ATPKnowledgePoint(ATPBase):
    # Pilot修复清单#5：主库 models.KnowledgePoint 也叫 "knowledge_points"（PK=kp_id+project），
    # 改名 atp_knowledge_points；注册键保持 "knowledge_points"。
    __tablename__ = "atp_knowledge_points"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    content = Column(Text, default="")
    source = Column(String(256), default="")
    created_at = Column(String(32), default="")


class TestCase(ATPBase):
    __tablename__ = "test_cases"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    case_id = Column(String(64), default="")
    title = Column(String(512), nullable=False)
    category = Column(String(64), default="")
    # WEB = 录制的浏览器用例（execution_engine=DOM）；
    # API = 结构化请求用例（execution_engine=SMOKE）。ATP 只承载这两类。
    case_type = Column(String(32), default="WEB")
    execution_engine = Column(String(32), default="DOM")
    priority = Column(String(16), default="P1")
    preconditions = Column(Text, default="")
    steps = Column(JSON, default=list)
    visual_assertions = Column(JSON, default=list)
    test_data = Column(JSON, default=dict)
    # 修复清单#14：tags 裸列（与 tags_json 并存、零读者）已删，tags_json 是唯一存储
    tags_json = Column(Text, default="[]")
    # 自动化状态机（本次重构统一口径）：
    #   MANUAL_ONLY      仅人工用例——没有执行步骤，不参与自动化执行
    #   DRAFT            AI 草稿尚未确认（历史数据默认位）
    #   PENDING_CONFIRM  AI 产出的执行步骤/请求待人工确认
    #   READY            执行步骤已确认，可调试与批量执行
    #   FAILED           上次执行失败
    automation_status = Column(String(32), default="MANUAL_ONLY")
    # 结构化执行步骤（Web：动作步骤数组；API：请求规格对象）——**唯一执行源**。
    # Web 与 API 共用本列，靠 execution_engine 区分解释器。
    exec_steps_json = Column(_MediumText, default="")
    # 执行步骤来源：RECORDED（录制）/ MANUAL（手编）/ AI_DRAFT（AI 草稿）/ API_CONTRACT（契约生成）
    exec_source = Column(String(32), default="")
    source = Column(String(32), default="AI_GENERATED")
    # M1-3：来源回引（"项目::来源类型::来源ID::时间戳"），导入前据此查重
    source_ref = Column(String(512), default="")
    # M3-4：依赖编排（用例 ID 列表）与执行阶段（setup / normal / teardown）
    depends_on_json = Column(Text, default="[]")
    phase = Column(String(16), default="normal")
    review_status = Column(String(32), default="PENDING")
    hit_count = Column(Integer, default=0)
    # M0 新增：自愈/风险/执行追踪
    selector_fingerprints_json = Column(Text, default="{}")
    risk_score = Column(Integer, default=0)
    last_passed_at = Column(String(32), default="")
    consecutive_pass_count = Column(Integer, default=0)
    consecutive_fail_count = Column(Integer, default=0)
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class CaseStep(ATPBase):
    __tablename__ = "case_steps"

    id = Column(String(64), primary_key=True, default=_uid)
    case_id = Column(String(64), nullable=False)
    step_no = Column(Integer, default=0)
    action = Column(Text, default="")
    expected = Column(Text, default="")
    data = Column(Text, default="")
    selector = Column(String(512), default="")
    created_at = Column(String(32), default="")


class TestRun(ATPBase):
    __tablename__ = "test_runs"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(256), default="")
    trigger_type = Column(String(32), default="MANUAL")
    # 修复清单#14：case_ids/env/summary/progress 裸列（与 *_json 并存、零读者）已删
    case_ids_json = Column(Text, default="[]")
    env_json = Column(Text, default="{}")
    status = Column(String(32), default="QUEUED")
    summary_json = Column(Text, default="{}")
    progress_json = Column(Text, default="{}")
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=1)
    parent_run_id = Column(String(64), nullable=True)
    cancel_requested = Column(Boolean, default=False)
    # M0 新增：执行模式/触发来源/CI 上下文
    execution_mode = Column(String(32), default="full")
    triggered_by = Column(String(32), default="manual")
    ci_context_json = Column(Text, default="{}")
    # 归属用例集（可空：临时“选用例执行”不归属任何集）
    suite_id = Column(String(64), default="")
    created_at = Column(String(32), default="")
    started_at = Column(String(32), nullable=True)
    finished_at = Column(String(32), nullable=True)


class TestResult(ATPBase):
    __tablename__ = "test_results"

    id = Column(String(64), primary_key=True, default=_uid)
    run_id = Column(String(64), nullable=False)
    case_id = Column(String(64), nullable=False)
    status = Column(String(32), default="PASSED")
    duration_ms = Column(Integer, default=0)
    step_results = Column(JSON, default=list)
    # 截图列表 base64 / DOM diff / 控制台日志都可能显著超过 64KB，升级到 MEDIUMTEXT
    # 修复清单#14：删除与 *_json 并存的冗余 JSON 裸列（screenshots/visual_diff/ai_diagnosis，
    # 无任何读取者，*_json 才是真实存储）
    screenshots_json = Column(_MediumText, default="[]")
    visual_diff_json = Column(_MediumText, default="{}")
    console_logs = Column(_MediumText, default="")
    ai_diagnosis_json = Column(_MediumText, default="{}")
    # M5 新增：回放相关字段
    video_url = Column(String(512), default="")
    # HAR 网络日志 + DOM 快照往往几 MB 级
    har_data_json = Column(_LongText, default="{}")
    dom_snapshots_json = Column(_LongText, default="[]")
    share_token = Column(String(128), default="")
    created_at = Column(String(32), default="")


class Bug(ATPBase):
    __tablename__ = "bugs"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    title = Column(String(512), nullable=False)
    description = Column(Text, default="")
    severity = Column(String(32), default="MAJOR")
    bug_type = Column(String(32), default="FUNCTIONAL")
    related_case_ids = Column(JSON, default=list)
    evidence = Column(JSON, default=dict)
    related_case_ids_json = Column(Text, default="[]")
    evidence_json = Column(Text, default="{}")
    cluster_id = Column(String(64), nullable=True)
    status = Column(String(32), default="OPEN")
    assignee = Column(String(128), default="")
    resolved_at = Column(String(32), default="")
    verified_run_id = Column(String(64), default="")
    ai_confidence = Column(Integer, default=75)
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class BugComment(ATPBase):
    """M4-1：Bug 状态流转与人工处理记录。"""
    __tablename__ = "bug_comments"

    id = Column(String(64), primary_key=True, default=_uid)
    bug_id = Column(String(64), nullable=False)
    project_id = Column(String(64), nullable=False)
    author = Column(String(128), default="")
    content = Column(Text, default="")
    action = Column(String(32), default="COMMENT")
    created_at = Column(String(32), default="")


class Report(ATPBase):
    __tablename__ = "reports"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    run_id = Column(String(64), nullable=False)
    summary = Column(Text, default="")
    risk_assessment = Column(Text, default="")
    # 修复清单#14：删除与 *_json 并存的冗余 JSON 裸列（coverage/metrics/risk_items/
    # coverage_gaps，无任何读取者，*_json 才是真实存储）
    coverage_json = Column(Text, default="{}")
    metrics_json = Column(Text, default="{}")
    risk_items_json = Column(Text, default="[]")
    coverage_gaps_json = Column(Text, default="[]")
    html_url = Column(String(512), default="")
    pdf_url = Column(String(512), default="")
    created_at = Column(String(32), default="")


class FinalReport(ATPBase):
    """M4-4：项目级跨运行终版测试报告。"""
    __tablename__ = "final_reports"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    version = Column(String(128), default="")
    run_ids_json = Column(Text, default="[]")
    metrics_json = Column(Text, default="{}")
    bug_summary_json = Column(Text, default="{}")
    coverage_json = Column(Text, default="{}")
    conclusion = Column(String(32), default="UNSIGNED")
    signoff_note = Column(Text, default="")
    signed_by = Column(String(128), default="")
    signed_at = Column(String(32), default="")
    html_url = Column(String(512), default="")
    pdf_url = Column(String(512), default="")
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class VisualBaseline(ATPBase):
    __tablename__ = "visual_baselines"

    id = Column(String(64), primary_key=True, default=_uid)
    case_id = Column(String(64), nullable=False)
    step_no = Column(Integer, default=0)
    image_url = Column(String(512), default="")
    image_path = Column(String(512), default="")
    mask_regions_json = Column(Text, default="[]")
    semantic_description = Column(Text, default="")
    version = Column(Integer, default=1)
    approved = Column(Boolean, default=False)
    created_at = Column(String(32), default="")


class ChatMessage(ATPBase):
    __tablename__ = "chat_messages"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    user_id = Column(String(64), default="")
    role = Column(String(32), default="user")
    message = Column(Text, default="")
    intent = Column(String(64), default="")
    references = Column(JSON, default=list)
    confirmation = Column(JSON, nullable=True)
    references_json = Column(Text, default="[]")
    confirmation_json = Column(Text, nullable=True)
    created_at = Column(String(32), default="")


# ---- M0 新增表 ----

class HealingEvent(ATPBase):
    """自愈事件记录 — M1 用例自愈引擎使用"""
    __tablename__ = "healing_events"

    id = Column(String(64), primary_key=True, default=_uid)
    case_id = Column(String(64), nullable=False)
    # 历史审计列：脚本实体已下线，新事件留空
    script_id = Column(String(64), default="")
    original_selector = Column(String(512), nullable=False)
    healed_selector = Column(String(512), nullable=False)
    healing_strategy = Column(String(64), nullable=False)
    success = Column(Integer, default=1)
    ai_reasoning = Column(Text, default="")
    created_at = Column(String(32), default="")


class BugCluster(ATPBase):
    """Bug 聚类 — M3 Bug 智能聚类使用"""
    __tablename__ = "bug_clusters"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    cluster_key = Column(String(256), nullable=False)
    bug_ids_json = Column(Text, default="[]")
    representative_bug_id = Column(String(64), default="")
    root_cause_summary = Column(Text, default="")
    severity = Column(String(32), default="MAJOR")
    status = Column(String(32), default="OPEN")
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class ExecutionMode(ATPBase):
    """执行模式配置 — M2 双模执行引擎使用"""
    __tablename__ = "execution_modes"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(256), nullable=False)
    mode_type = Column(String(32), nullable=False)
    config_json = Column(Text, default="{}")
    created_at = Column(String(32), default="")


class APIKey(ATPBase):
    """API 密钥 — M4 API 开放平台使用"""
    __tablename__ = "api_keys"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(256), default="")
    key_hash = Column(String(256), nullable=False)
    permissions = Column(JSON, default=list)
    enabled = Column(Boolean, default=True)
    last_used_at = Column(String(32), default="")
    created_at = Column(String(32), default="")


class WebhookConfig(ATPBase):
    """Webhook 配置 — M4 API 开放平台使用"""
    __tablename__ = "webhook_configs"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    url = Column(String(512), nullable=False)
    events = Column(JSON, default=list)
    enabled = Column(Boolean, default=True)
    secret = Column(String(256), default="")
    created_at = Column(String(32), default="")


# ---- M5-1 页面探索 + 元素库（🟢 只动 PILOT 侧）----
#
# 设计依据见 docs/M5_UI自动化方案调研_2026-09-21.md：录制/编排/执行三个环节都要
# 「接地」——步骤里引用的元素必须来自真实探索过的元素库，而不是让 AI 凭空生成
# 选择器。这两张表就是那个元素库：
#   ui_pages    一次页面探索的结果（页面身份 + 截图 + 采集统计）
#   ui_elements 页面上被采集到的交互元素（稳定键 + 多策略候选）


class UIPage(ATPBase):
    """M5-1：一次页面探索记录（项目级）。"""
    __tablename__ = "ui_pages"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(256), default="")
    url = Column(String(1024), default="")
    title = Column(String(512), default="")
    # 登录态与采集口径（login_attempted/succeeded、element_count、source）
    meta_json = Column(Text, default="{}")
    screenshot_path = Column(String(512), default="")
    element_count = Column(Integer, default=0)
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class UIElement(ATPBase):
    """M5-1：元素库里的一条元素（可被编排步骤引用）。

    ``stable_key`` 是人工可读且项目内唯一的业务键（如 ``login.username``），
    ``candidates_json`` 存多策略候选（data_testid/aria/text/css/xpath），
    录制、可视化编排与自愈都只允许在这个候选集合里选，禁止自由生成选择器。
    """
    __tablename__ = "ui_elements"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    page_id = Column(String(64), default="")
    page_url = Column(String(1024), default="")
    name = Column(String(256), default="")
    stable_key = Column(String(256), default="")
    role = Column(String(64), default="")
    tag_name = Column(String(32), default="")
    label = Column(String(256), default="")
    primary_selector = Column(String(512), default="")
    candidates_json = Column(Text, default="[]")
    # EXPLORED（页面探索）/ RECORDED（录制）/ MANUAL（人工补充）
    source = Column(String(32), default="EXPLORED")
    status = Column(String(32), default="ACTIVE")
    usage_count = Column(Integer, default=0)
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


class TestSuite(ATPBase):
    """用例集：有序的用例集合，是批量执行的主单位。

    执行记录通过 ``test_runs.suite_id`` 归属到用例集，报告可按集维度统计；
    「临时选用例执行」的 run 不归属任何集。
    """
    __tablename__ = "test_suites"

    id = Column(String(64), primary_key=True, default=_uid)
    project_id = Column(String(64), nullable=False)
    name = Column(String(256), nullable=False)
    description = Column(Text, default="")
    tags_json = Column(Text, default="[]")
    # 有序用例 ID 列表（执行顺序即列表顺序）
    case_ids_json = Column(_MediumText, default="[]")
    created_at = Column(String(32), default="")
    updated_at = Column(String(32), default="")


# 注册键 = Repository(table_name) 的调用名（API 契约），与 ORM __tablename__ 解耦：
# Pilot修复清单#5 后 settings/projects/knowledge_points 三张表物理名带 atp_ 前缀，
# 但 Repository("projects") 等调用点零改动。
_DB_MODELS: dict[str, type[ATPBase]] = {
    "settings": Settings,
    "projects": ATPProject,
    "api_specs": ApiSpec,
    "knowledge_points": ATPKnowledgePoint,
    "test_cases": TestCase,
    "case_steps": CaseStep,
    "test_runs": TestRun,
    "test_suites": TestSuite,
    "test_results": TestResult,
    "bugs": Bug,
    "bug_comments": BugComment,
    "reports": Report,
    "final_reports": FinalReport,
    "visual_baselines": VisualBaseline,
    "chat_messages": ChatMessage,
    # M0 新增表
    "healing_events": HealingEvent,
    "bug_clusters": BugCluster,
    "execution_modes": ExecutionMode,
    "api_keys": APIKey,
    "webhook_configs": WebhookConfig,
    # M5-1 元素库
    "ui_pages": UIPage,
    "ui_elements": UIElement,
}


def get_model(table_name: str) -> type[ATPBase]:
    model = _DB_MODELS.get(table_name)
    if model is None:
        raise KeyError(f"Unknown aitestpilot table: {table_name}")
    return model
