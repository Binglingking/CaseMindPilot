# CaseMindPilot 版本变更记录

> 所有功能变更、Bug 修复、设计决策均在此文件维护。
> 详细设计文档见 `design/` 子目录，参考示例见 `examples/` 子目录。

---

## 版本格式说明

采用语义化版本号 `MAJOR.MINOR.PATCH`：
- **MAJOR**：架构级变更（如数据库迁移、框架切换）
- **MINOR**：新功能模块
- **PATCH**：Bug 修复、小优化

条目格式：`[版本号] — YYYY-MM-DD · 变更摘要`

---

## [Unreleased] — 进行中

### 修复：报告截图无法显示、报告详情布局、调试浏览器窗口尺寸跳动（2026-09-24）

**报告截图无法显示（根因 3 处）**：
1. 前端直接用了后端返回的 `/artifacts/...` 路径，而前端跑在 `APP_PREFIX` 下（生产 nginx 只转发 `/v2/tc-lapp-casemind/*`），该路径被当成前端静态资源命中 SPA fallback 返回 `index.html`。新增 `artifactUrl()` 统一补应用前缀，报告详情/用例调试/Bug 证据三处引用一并修正。
2. 报告 HTML 自身也把截图写成 `/artifacts/...`；改为按 `APP_ROOT_PATH` 拼绝对路径（`_screenshot_url`），本地无前缀时保持 `/artifacts/...`。
3. 后端只把 artifacts 挂在 `/artifacts`，生产前缀下不可达；`main.py` 追加 `APP_ROOT_PATH/artifacts` 挂载，`deploy/nginx.conf` 追加对应反代，`vite.config.js` 追加 dev 代理（本地开发也能看到截图）。

**报告详情布局优化**：原先把 `metrics` 的英文 key 平铺成一堆小卡片（`root_cause_categ` 还被截断、值在上标签在下）。改为分组呈现 —— 执行结论 / 缺陷与根因 / 覆盖 / 其它指标，指标中文标签 + 数值在下、按语义着色（失败与未关闭 Bug 标红、通过率满分标绿、未执行标灰），百分比与毫秒自动带单位。执行逐步明细改为卡片式：用例头（状态/编号/耗时/步骤数/截图数）+ 步骤行（动作/状态/耗时/说明），API 步骤展示请求与响应参数，WebUI 失败步内嵌截图并支持点击放大与新窗口打开；浮窗头部吸顶、body 内滚动。

**调试浏览器窗口忽大忽小（根因 2 处）**：
1. 录制会话完全没有设置 viewport，用的是 Chromium 默认 1280x720；而调试执行用的是项目配置（如投放管理平台 1920x900）。两者尺寸不同，来回切换就像在"忽大忽小"。现在录制会话从项目测试环境读取视口，并用 `--window-size` 让窗口一开就是目标尺寸（避免"先按默认开再被撑大"的跳动）。执行侧同样加 `--window-size`；录制录像尺寸也不再写死 1440x900，改为跟随实际视口。
2. 顺带修掉一个会让失败结果丢失步骤与截图的真 bug：外层 `asyncio.wait_for` 预算与 Playwright 自身动作超时撞车，导致"某一步失败"被当成整体超时掐断，`step_results` 退化成 `UNKNOWN` 且逐步截图全丢。现在单步超时由 `context.set_default_timeout` 生效、外层预算额外留 30s 缓冲，且外层超时也会从已完成的步骤补齐 `flow_results`。

**验证**：后端全量 **886 passed**（CaseMind 侧 562 个非 ATP 测试不受影响）；前端 `npm run build` 通过；真实 Chromium 验证「失败执行 3 步（前 2 步通过、第 3 步失败）逐步截图全部生成且 HTTP 200」「报告浮窗内 3 张截图自然尺寸 1920x900 全部渲染」「录制窗口与执行窗口尺寸一致（1936x988 / viewport 1920x900）」；新增 3 条回归锁覆盖应用前缀、录制视口与超时预算。


### ATP 用例体系重构二期 — 需求并入 CaseMind、用例按类型拆分、场景串联（2026-09-23）

**需求管理整体移除**：ATP 不再有自己的需求实体、页面与接口（`requirements` / `feature_points` / `pipeline_runs` 三表已删）；需求与文档统一在 CaseMind 的目录管理 / AI 用例库里看。依赖需求的一键执行流水线（`routes_pipeline.py`）、CaseMind 反向同步（`/sync/cases-to-casemind`）、按需求分组的用例文件视图（`/case-files`）、导入源（`/import/sources`）、接口文档「关联需求」下拉、Chat 需求草稿、开放平台 `/v1/requirements/parse` 与 `/v1/cases/generate`、工作台「需求数」统计一并下线。

**用例按类型拆两页**：侧栏「用例资产」改为 WebUI 用例 / API 用例 / 场景。`GET /cases` 支持 `kind=web|api` 过滤与关键词/状态筛选；新增 `POST /cases`（建空用例）、`DELETE /cases/{id}`（连带清理场景成员）、`POST /cases/{id}/duplicate`。ATP 只承载两类可执行用例，不再与 CaseMind 功能用例有任何关联（`requirement_id` / `mapped_test_point_ids` 列已移除，`case_type` 归一为 `WEB` / `API`）。

**录制即建用例**：`POST /ui-flows/record-sessions` 支持只给 `title` 就直接创建 WebUI 用例并开始录制；结束后步骤写入该用例并置「可执行」。WebUI 用例页提供录制 / 执行步骤 / 调试运行 / 加入场景 / 复制 / 重命名 / 删除 / 导出与导入步骤 JSON / 批量调试运行；元素库降为内部能力（侧栏移除入口，改为页内抽屉 + 录制面板与步骤编辑器内维护），「探索页面」批量采集移除。

**API 用例页双 Tab**：Tab 1 是 API 用例（页内直接运行，smoke 方式不启动浏览器，结果就地展开 method/path/状态码/耗时/断言/实际）；Tab 2 是接口文档（沿用导入与端点浏览，选中端点生成 AI 推断的请求草稿 → `待确认`，确认后才可执行）。API 用例不再有「关联需求」。

**场景（原用例集）**：数据层沿用 `test_suites` 表与 `test_runs.suite_id`（仅前端语义与文案改称「场景」）；成员允许 WebUI 与 API 用例**混排**、保序去重、上下移动；场景页负责组建与整场景执行，并显示最近一次结果概要。

**报告逐步可视化**：WebUI 执行**失败时逐步截图**（失败步及之前的截图落盘并写入 `step_results[i].screenshot`；执行成功则删除图片并清掉步骤里的引用，只留最终截图）。API 每步在 `step_results[i]` 增补 `request_summary`（method/path/headers/body **不脱敏**）与 `response_summary`（状态码/耗时/响应片段）。HTML 报告的执行结果区由单表改为**逐步展开列表**（WebUI 附截图缩略图、API 附完整参数），PDF 同步改造（截图以路径呈现），报告详情浮窗内嵌同样的带图步骤列表。

**数据迁移**：备份后执行 `migrate_case_refactor.py`（要求 `backup_confirmed=True`，幂等）。删除 1021 条 CaseMind 导入的功能用例及其描述步骤；删除 requirements / feature_points / pipeline_runs 三表；`test_cases` 按 ORM 元数据**重建**（彻底移除 `requirement_id` 等历史列，含老的 NOT NULL 约束）；`test_suites`（场景）保留。

**验证**：后端全量 **886 passed**（含 562 个非 ATP 的 CaseMind 侧测试，确认未受影响）；前端 `npm run build` 通过；真实 Chromium 端到端跑通「新建 WebUI/API 用例 → API 页内运行（步骤参数与响应完整落库）→ WebUI 失败执行逐步截图 → 成功执行清理截图 → 场景混排整场景执行 2/2 通过 → 报告渲染逐步明细」。


### 自动化平台流程重构 — 录制直连用例、执行步骤为唯一执行源（2026-09-23）

**导航重构**：侧栏由 13 项平铺改为四组分类 —— ① 工作台；② 用例资产（需求 / 接口文档 / 用例 / 用例集 / 元素库）；③ 调试与执行（用例调试 / 执行管理）；④ 结果与质量（报告 / Bug / 视觉基线 / 回归推荐 / 资产库）；「测试助手」独立保留。

**录制并入用例**：录制会话改为**绑定用例**（新建或关联已有），会话结束把步骤直接写进 `test_cases.exec_steps_json` 并置「可执行」；删除独立的 `UIFlow` 实体与 `ui_flows` 表，删除独立的「UI 编排」页。续录载入已有步骤，重录从零开始。

**执行源统一**：`TestCase.exec_steps_json` 是唯一执行源 —— Web 用例为结构化动作步骤（沿用 41 项动作目录 + 元素库接地），API 用例为结构化请求。删除 `AutomationScript` 与 `automation_scripts` 表，以及全部 Python 脚本执行路径（`db_worker` 脚本执行、`llm_generate_dom_script`、脚本审核端点、流水线脚本审核门）。

**状态机**：`仅人工`（无执行步骤）→ `待确认`（AI 产物）→ `可执行` → `已验证`/`失败`。录制与手工编排直接可执行；AI 产物（一句话草稿、契约推断请求、流水线生成用例）一律进待确认区，人工确认后才可执行。

**调试与用例集**：用例详情与「用例调试」页支持单用例调试运行（可见浏览器 + 实时步骤 + 截图/控制台/动作轨迹），复用既有 `POST /runs` 与 SSE 通道，不新建执行引擎。新增 `TestSuite`（名称 + 描述 + 标签 + 有序用例列表）与 CRUD/整集执行；`test_runs.suite_id` 承载执行记录归属，执行管理与报告可按集筛选。

**数据迁移**：备份 `data/casemindpilot.db` 后执行幂等迁移（`migrate_flow_refactor.py`，要求 `backup_confirmed=True`）。清空 198 条自动化用例、238 条脚本、18 条执行、92 条结果、13 个 Bug、11 份报告、1 条视觉基线；原流程步骤并入对应用例；其余 1021 条文本用例转「仅人工」；删除 `automation_scripts` / `ui_flows` 表。

**验证**：后端全量 **900 passed**（含 562 个非 ATP 的 CaseMind 侧测试，确认未受影响）；前端 `npm run build` 通过；真实 Chromium 端到端跑通「录制 → 停止保存 → 调试运行（8 步全通过）→ 加入用例集 → 整集执行（1 通过 + 1 仅人工跳过）」。

### 报告中心显示与预览修复（2026-09-22）

- **报告名称**：报告列表与详情改为显示关联执行任务名称；新增乱码修复与不可恢复文本的稳定 ID 兜底，避免直接展示 `run_id` 或替换字符。
- **HTML/PDF**：新增受控报告文件接口，返回正确的 UTF-8 HTML / PDF 类型与内联响应；前端下载时携带项目身份/密码头，避免应用前缀或项目守卫导致文件打开失败。
- **交互方式**：报告详情改为浮窗；HTML 使用 iframe、PDF 使用内嵌 PDF 对象预览，不再打开新标签页或出现 `about:blank`。
- **验证**：报告接口回归 3 项通过；后端全量 **910 passed**；前端构建与 SSR 3/3 通过。

### 平台融合 M5-2 / M5-3 / M5-4 — 录制、可视化编排与声明式执行器（2026-09-21）

- **中枢模型**：新增 `ui_flows` 表（项目级结构化步骤流程），作为「录制 → 编排 → 执行」三环节的共同载体，替代「拿功能用例文本让 AI 自由操作浏览器」的不可复现路径；纳入项目删除级联。
- **M5-2 录制**：新增 `POST /ui-flows/record`，把 Playwright codegen 的 Python 产物解析为结构化步骤并接地到元素库；未命中元素保留原定位表达式并标记 `unbound`，绝不编造选择器。新增语义令牌匹配 `selector_tokens()`，使 `get_by_test_id('x')` 与 `[data-testid="x"]` 等同义写法可对齐——实测真实站点接地命中率由 1/4 提升到 4/4。
- **M5-3 可视化编排**：新增流程 CRUD 与前端「UI 编排」页，步骤可视化增删改排序、元素从元素库下拉选取（未接地元素高亮）；新增 `POST /ui-flows/{id}/nl-draft`，自然语言只产出步骤意图（action + stable_key），提示词禁止输出 CSS/XPath，由系统接地元素库后交人工确认。
- **M5-4 声明式执行器**：新增 `POST /ui-flows/{id}/compile`，先白名单校验步骤（动作/元素/value/expected），再编译为确定性 Playwright 脚本（`async def test_case(page)`）；相对路径编译为 `f"{BASE_URL}/…"`。编译产物经 M2-4 校验以 `GENERATED` 写入脚本、用例回置 `SCRIPT_PENDING_REVIEW`，未接地元素时拒绝编译。执行沿用 M2-3 的 `storage_state`/`CREDENTIALS`/`BASE_URL` 契约。
- **前端**：CodeMirror 与 python 语言包改为懒加载（沿用 `ScriptReviewDialog` 策略），主包体积仅增加约 12KB。
- **验证**：`test_atp_m5_2_3_4.py` 29 项通过；后端全量 **906 passed**；前端构建通过；真实端到端（临时迷你站点）验证「探索 → 录制解析 → 接地 → 编译」全链路，4 个元素动作全部接地成功。

---

### 平台融合 M5-0 — 流水线状态持久化（2026-09-21）

- **问题**：需求管理「一键执行」的流水线进度此前只存内存注册表，切换页面/刷新/后端重启后进行中的任务不再显示，也无法继续操作或查看。
- **修复**：新增 `pipeline_runs` 表持久化流水线快照（进度、事件、待审核用例/脚本集合、run 关联）；`/pipeline` 列表与详情、`approve-cases`/`approve-scripts` 全部改为从数据库恢复；后端启动时把残留 `RUNNING` 流水线标记为 `INTERRUPTED`，不假装仍在执行。
- **任务中心**：流水线投射为全局任务（kind `atp_pipeline`，任务 ID 按项目稳定），任务卡新增「查看」按钮跳回需求管理；等待人工审核时任务显示为「已暂停」。
- **前端恢复**：需求管理页恢复优先级为 URL `pipeline_id` → 本地存储 → 项目活跃流水线；新增 `INTERRUPTED` 状态与「重新发起流水线」入口。
- **验证**：`test_atp_m2_2.py` 18 项通过（含新增「待审核流水线可从数据库恢复」）；前端构建通过。

---

### 平台融合 M5-1 — 页面探索 + 元素库（2026-09-21）

- **背景**：依据 `docs/M5_UI自动化方案调研_2026-09-21.md` 的市场对标结论——录制、可视化编排与自愈引用的元素必须来自真实探索过的元素库（接地/grounding），不允许 AI 从需求文本凭空生成选择器。
- **数据模型**：新增 `ui_pages`（页面探索记录：标题、URL、采集统计、登录态）与 `ui_elements`（元素：稳定键、角色、多策略候选、来源、状态），均纳入 M1-1 项目删除级联。
- **采集能力**：新增 `backend/aitestpilot/element_library.py`——`explore_pages()` 复用页面感知的登录/导航启发式逐页采集；`build_candidates()` 按 `data-testid → aria → name → placeholder → id → text → cssPath` 生成候选（与自愈候选同口径，全部可被 `page.locator()` 直接消费）；`elements_from_snapshot()` 保证页内稳定键唯一、无定位特征的元素不入库。
- **接口**：新增 `/api/atp/ui-library/explore`（触发探索入库）、`/pages`、`/elements`（列表与过滤）、元素新增/编辑/软删除（停用为 `RETIRED`，保留历史引用）。
- **前端**：新增「元素库」页（侧栏「元素库」）：一键探索、按页面/关键词/状态过滤、元素编辑弹窗（候选选择器只读展示）。
- **验证**：`test_atp_m5_1.py` 15 项通过；前端构建通过。

---

### 红线修复 — 自愈不得静默改写主定位器（2026-09-21）

- **问题**：自愈成功后原先直接覆盖指纹的 `primary_selector`，且执行器会持久化改写脚本代码。业界已知该模式会导致「测试被悄悄修到错误元素上仍继续通过」（mask drift 假绿）。
- **修复**：自愈只写入**建议候选**并在指纹上标记 `pending_review`（附 `healed_from`/`healed_to`/`healed_at` 审计痕迹），主定位器保持脚本原始表达式，确保自愈匹配契约不受影响；新增人工确认入口 `GET /api/atp/self-healing/pending` 与 `POST /api/atp/self-healing/confirm`（接受/拒绝）；脚本代码改写从「落库」改为「仅内存修补」，正式变更仍必须走 M2-4 的保存/审核闸门。
- **验证**：`test_atp_red_line_healing.py` 10 项通过；`test_atp_m2_5.py` 30 项保持全绿。

---

### 前端一致性修复 — ATP 工作台与项目密码守卫（2026-09-21）

- **工作台请求统一**：`TestDashboard` 不再绕开 ATP API 客户端直连 `fetch`；运行、用例、Bug、需求全部改走统一客户端，自动携带项目身份与密码头，并兼容分页信封 `{items}`。403 错误对象不再被当作数组调用 `.filter()`，修复 `runs.filter is not a function`。
- **受保护项目前置拦截**：ATP 路由新增项目访问门。当前项目启用密码但本地没有有效密钥时，不再让工作台、需求、用例、执行、Bug、报告等页面并发请求并刷出 403；改为显示“项目需要解锁”引导并跳转项目设置。
- **一键执行任务恢复**：需求管理的一键流水线现注册到全局任务中心；切页、刷新或从浮窗点击“查看”均可回到同一条流水线。任务 ID 按项目持久化在浏览器本地，审核等待态显示为“已暂停”，审核并执行后切换为“已完成”。
- **错误体验**：通用错误组件统一中文兜底与“重试”按钮，工作台重试改为重新拉取数据，不再整页刷新。
- **验证**：后端 `test_atp_m2_2.py` 17 项通过（含全局任务中心等待/完成态断言）；前端 `vite build` 通过；3 个 SSR 冒烟脚本通过；浏览器真实加载 ATP 工作台空态时控制台无 error。

---

### 平台融合 M3-1 — OpenAPI / Swagger 接口契约导入（2026-09-21）

- **数据模型**：新增 `api_specs`（项目级名称、版本、格式、原始 JSON/YAML、来源 URL、归一化端点清单、端点数）；纳入 M1-1 项目删除级联，避免接口文档成为孤儿数据
- **解析器**：新增 `backend/aitestpilot/api_spec.py`，支持 OpenAPI 3.x / Swagger 2.0、JSON/YAML、本地 `$ref`、路径/查询/Header 参数、请求体和响应 schema 的轻量归一化；拒绝空/非对象/非支持版本，文档大小限制 5MB
- **导入 API**：支持粘贴内容、上传 `.json/.yaml/.yml`、http/https URL；URL 下载限 20 秒、5MB、仅 UTF-8。支持列表、详情与删除
- **前端**：新增 `/atp/api-specs` 接口文档页与侧栏/需求管理入口，三栏查看文档、端点树及参数/请求体/响应 schema
- **回归**：`test_atp_m3_1.py` 11 项；真实数据库验收“导入 → 端点浏览 → 删除项目级联清理”通过

---

### 平台融合 M3-2 / M3-3 / M3-4 — 契约生成、变量链路与依赖编排（2026-09-21）

**M3 至此 4/4 全部完成。**

- **M3-2 契约生成**：`POST /api/atp/api-specs/{id}/generate-cases` 基于所选端点及可选需求生成 `API` 用例与待审核 SMOKE 脚本；输出请求必须通过 method/path 契约白名单校验，拒绝 LLM 编造静态 Authorization/Cookie/Token，只允许 `{{token}}` 等运行时变量占位；前端端点详情页可选需求一键生成。真实 LLM 验收通过。
- **M3-3 Smoke 变量链路**：新增 `{{变量}}` / 嵌套变量模板、`capture` 响应字段捕获、跨步骤/跨用例变量上下文、项目凭证内存注入；新增 regex/负向文本/负向状态/响应头/耗时/不等于断言，支持 `$.` JSON 路径，消费项目超时配置。真实 HTTP 链路“登录捕获 token → 带 token 调订单接口”通过。
- **M3-4 编排**：`TestCase` 增 `depends_on_json` / `phase`；执行器做拓扑排序与 setup/normal/teardown 阶段编排，循环/缺失依赖/失败下游统一固化为可追溯 SKIPPED；用例管理新增编排弹窗。真实 HTTP 编排“setup → login → order → teardown”在乱序提交时仍按正确顺序执行，并自动传 token。
- **附带修复**：`max_retries=0` 原被 `or 1` 误转成一次重试，现正确表示不重试。
- **回归**：`test_atp_m3_1.py` 15 项、`test_atp_m3_3.py` 6 项、`test_atp_m3_4.py` 5 项；真实验收均通过。

---

### 平台融合 M4-1 / M4-2 — Bug 生命周期与复验闭环（2026-09-21）

**M4 至此 5/5 全部完成。**

- **M4-1 生命周期**：Bug 新增处理人、更新时间、修复时间、复验运行字段；新增 `bug_comments` 时间线表；实施 `OPEN → FIXED → VERIFIED → CLOSED` 状态机和任意状态 `REOPENED`；新增详情、更新、评论 API。TestBugs 改为详情抽屉，支持状态操作、处理人、证据与时间线。
- **M4-2 自动复验**：`POST /bugs/{id}/verify` 按关联用例创建复验 run；执行器复验收尾自动全通过关闭 Bug、失败/跳过重开 Bug，并写新证据和处理记录。详情页可直接发起复验。
- **M4-3 数据驱动报告**：执行收尾顺序改为“结果 → 复验 → 聚类 → 根因 → 风险 → 报告 → webhook”；报告改查当前全部 Bug 生命周期状态，聚合状态分布、聚类数、根因分类/置信度；HTML/PDF 新增 Bug 状态、聚类和根因章节，报告中心正确显示嵌套状态分布。
- **M4-4 终版报告**：新增 `final_reports`、跨运行聚合生成/签署/HTML/PDF、报告趋势与两次报告对比；生成登记 `atp_final_report` 任务；报告中心新增版本输入、生成、签署入口。
- **M4-5 回归与 webhook**：回归推荐页可勾选一键创建 `regression` run；新增 `bug.updated` / `bug.verified` / `bug.closed` / `bug.reopened` webhook，手动操作与自动复验闭环都会发送；API v1 webhook 默认事件集同步更新。
- **附带兼容修复**：项目清理器在旧数据库尚未创建新表时不再把“表不存在”当删除失败；Bug JSON 原生空字段现在会回退读取历史 `*_json` 数据。
- **回归**：`test_atp_m4_1.py` 6 项、`test_atp_m4_2.py` 5 项、`test_atp_m4_3.py` 3 项、`test_atp_m4_4.py` 5 项、`test_atp_m4_5.py` 4 项；后端全量 **832 passed**，前端构建 + 3 个 SSR 冒烟通过。

---

### 验收发现项优化 — 虚拟目录路径 + 指纹逐页采集（2026-09-21）

按用户要求优化验收中记录的两个问题，**明确不影响历史已有文件**。

**1. 虚拟文件夹路径畸变（既有问题，非 M1/M2 引入）**
- **根因**：`core/folders.py` 的 `add_folder`/`remove_folder` 对所有路径统一 `Path().resolve()`，把虚拟路径 `uploads://proj` 的第二个斜杠吃掉，变成带盘符前缀的畸形形态；`folder_service` 又用 `startswith("uploads://")` 判断，于是判空 → 虚拟目录统计恒为 0（文档其实已正确入库，仅统计与展示失真）
- **修复**：新增 `virtual_project()` / `is_virtual_path()` / `normalize_folder_path()`——虚拟路径保留双斜杠、真实路径仍做绝对化；读取端改用统一判定（兼容三种历史形态：正确 / 相对畸形 / 绝对畸形）
- **历史数据兼容（重点）**：新增 `repair_legacy_virtual_paths()`，**只就地修正 `source_folders` 表的路径字符串，绝不移动/删除任何文件**；幂等可重复执行；已接入启动流程，其他环境启动时自动修复
- **验证**：真实库执行后仅修正 1 行畸形路径、4 条真实路径原样保留、幂等复验 0 行；Udata 目录统计由 **0 → 1 个文件 / 41776 字节**；其他项目统计不变；4 份上传文档、136 个产物、10 个项目全部完好（迁移前已备份 `memory/casemind.db.bak_*`）
- **回归**：新增 `test_folders_virtual_path.py`（12 项）

**2. M2-5 指纹覆盖率（多页流程）**
- **问题**：指纹原本在执行**结束**时采集，此时页面已离开前置页面（实测跨页脚本 6 个定位只采到 1 个），自愈价值大幅削弱
- **修复**：`_ActionRecorder` 增加 `capture_target()` 钩子——**动作发生前**即时采集该定位指纹（此刻元素必定在场）；`_collect_fingerprints` 合并两条来源（过程中采集为主 + 结束时轨迹兜底补齐），并去重
- **验证**：真实浏览器跑跨页脚本（登录页 3 元素 → 工作台 → 订单页），覆盖率由 **1/6 → 6/6**；单页流程行为不变
- **回归**：`test_atp_m2_5.py` 由 20 项扩展至 26 项

**总回归**：后端全量 **783 passed**（基线 765）；前端构建通过。

---

### M1 + M2 完整测试验收（2026-09-21）

对 M1/M2 融合功能与 CaseMind 基础功能做了一次真实环境端到端验收（真实服务 + 真实 LLM + 真实浏览器），非仅单测。

**验收环境**：本地服务（后端 8900 / 前端 5174）、真实 LLM（OpenRouter，实测可用）、已装 Playwright chromium、验收用迷你站点（真实 HTTP 服务）。

**A 静态回归基线**
- 后端全量 pytest：**765 passed**
- 前端生产构建通过；3 个 SSR 冒烟脚本 PASS

**B CaseMind 基础功能（不受影响）** — 12/12
项目列表 / 特性开关 / 模型列表 / 任务中心 / 目录树 / 输出列表 / 记忆版本 / 历史用例 / 历史XMind / 推断统计 / 知识库 / 任务清单，全部 200。
另验证导出真实可用：Excel 导出为合法 XLSX（11KB，正确 MIME）、XMind 导出为合法 zip。

**C M1 融合功能** — 9/9
- M1-6 密码守卫：受保护项目 ATP 端点无密钥 403、错误密钥 403、头部方式 403；探活与无项目身份请求放行（不误伤）
- M1-1 删除前数据量统计（只读）、项目名校验
- M1-3 导入源含全部 7 类（含 batch_outputs / xmind_outputs / req_analysis）、逐项错误回报

**D M2 融合功能** — 22/22
- M2-1 环境配置：创建项目即写入、列表带 env_configured、更新生效
- 真实 AI 链路：需求解析（18 测试点 / 4 功能点 / 7 模糊点，28.6s）、用例生成（18 条）
- M2-4 脚本：AI 真实生成 13k 字符脚本 → 读取 → PUT 保存并回置 GENERATED → 用例回置 SCRIPT_PENDING_REVIEW → 审核通过
- 真实执行：真实浏览器跑通迷你站点，run PASSED、动作轨迹 5 条、用例 VERIFIED
- M1-5 任务中心：ATP 执行进入全局任务流（kind=atp_run、已收尾、total 同步）
- M1-2 反向同步：按文件整批同步 18 条 → 产出 `[PILOT] 登录需求.md` → 出现在 CaseMind 用例库 → 重复同步提示 duplicate
- M1-1 删除联动：删除前统计 → 删除 → 级联清理（case_steps 64 / test_cases 18 / test_runs 1 / reports 1 / project_env 1）→ 删除后数据为空
- M2-5 指纹：真实执行后采集到指纹（796 字符、6 候选）并镜像到脚本行

**验收中发现并修复的真实缺陷**
- **项目清理协程泄漏**（本轮 M1-1 引入）：服务端（已有事件循环）调用清理时，实现先建协程再被 `asyncio.run` 拒绝，留下 `coroutine '_purge_async' was never awaited` 且**清理实际未执行**。已抽出 `_run_sync(coro_factory)` 先探测循环再创建协程，并补回归测试。真实服务内复验：返回 `atp_purge.ok=True` 且日志无泄漏。

**验收中记录、但确认与 M1/M2 无关的既有问题（未修）**
- **发现 P2**：CaseMind 的 `source_folders` 存了畸形路径 `D:\...\uploads:\<项目>`（应为 `uploads://<项目>`），根因是 `folder_service` 用 `Path` 归一化丢掉了双斜杠，导致 `startswith("uploads://")` 判空、目录统计显示 0（但文档已正确入库 `uploaded_documents`，问答可检索）。该行由 K8s 部署提交 `593170f`（2026-07-27）引入，本轮从未改动 `folder_service.py` / `document_store.py`，**属既有问题，不是回归**。
- **M2-5 指纹覆盖率局限**：指纹在执行结束时采集，此时页面已离开前置页面，故多页流程只采到末页元素的指纹（实测 4 个定位采到 1 条）。不影响正确性，但削弱自愈价值，建议后续改为执行过程中逐页采集。

**结论**：M1/M2 融合功能与 CaseMind 基础功能均通过验收，未发现融合导致的 CaseMind 回归。

---

### 平台融合 M1 收尾 — 删除联动 / 反向同步 / 项目密码覆盖（2026-09-20）

三项 🔴 经用户确认后落地，M1 至此 6/6 全部完成。

**M1-1 第 3 点 删除联动（用户确认：级联删除）**
- 新增 `backend/aitestpilot/project_purge.py`：`count_project_data`（只读统计）+ `purge_project_data`（级联清理以 project_id 归属的全部 ATP 行 + 环境配置行；`case_steps`/`test_results` 无 project_id，按已删父行 id 反查）
- `ProjectManager.delete` 先清 ATP 再把结果放进返回值（`atp_purge`）；**清理失败绝不让 CaseMind 项目删除失败**（红线，有守门测试）
- 新增只读端点 `GET /api/projects/{name}/atp-data`；前端删除改为专用确认弹窗——高亮红色区块列出将删内容 + 逐表数据量标签，确认按钮用危险色

**M1-2 反向同步（用户确认：按「整个文件」整批）**
- 新增 `POST /api/atp/sync/cases-to-casemind`：以需求文件为单位整批写入 CaseMind 用例库（`write_output`，kind=testcase）
- 来源标记：文件名前缀 `[PILOT]` + 标题「（来源：PILOT）」+ 用例标签「来源：PILOT」；保留模块/类型/标签/步骤/预期
- 重复同步返回 `duplicate` 提示，需 `overwrite: true` 覆盖；默认不自动同步（守住单向数据流修订边界）
- 前端 `TestCases` 文件详情页新增「同步到 CaseMind」按钮
- **真实端到端**：产出 `[PILOT] 登录需求.md`，用例/模块/步骤/预期全部正确保留

**M1-6 PILOT 端点纳入项目密码（用户确认：实施）**
- 后端 `project_access_guard` 扩展：`/api/atp/*` 除项目头外，可从查询串取 `project_id`/`project` 推断身份（纵深防御）；无法确定身份时放行避免误伤
- 前端 ATP 客户端（`api/client.js`）所有请求统一带 `X-CaseMind-Project` + `X-CaseMind-Key`（复用项目密钥），multipart 同样带头
- **真实端到端**：受保护项目无密钥由原先 200（漏洞）变为 **403**，正确密钥放行，错误密钥拒绝，未设密码项目与探活不受影响
- 注意：已开密码项目在 PILOT 首次访问需输密码；外部直调方需补带头

**回归总览**：新增 `test_atp_m1_round2.py`（19 项），后端全量 **764 passed**（基线 745）；前端构建 + 3 个 SSR 冒烟通过；M1-2/M1-6 均做真实端到端验证。

---
### 平台融合 M1 首轮 — 项目体系统一 / 导入桥 / 深链 / 任务中心（2026-09-20）

依据 `docs/平台融合与升级计划.md` M1。本轮完成 4 项（其中 M1-1 为部分完成），3 个 🔴 项待确认未动。

**M1-1 项目体系统一（第 1/2 点）⚠️ 部分完成**
- 第 1 点已在 M2-1 顺带完成（`atp_projects` 具备 `project_name` 关联键 + 环境配置字段）
- 第 2 点：新增 `_ensure_casemind_project()`（查 CaseMind 项目，DB + 目录兜底），替换三处误用 uuid 主键查 `atp_projects` 的实现——`routes_api_v1`、`routes_ci`（顺带补上原本缺失的校验）、`routes_self_healing`（**两处** base_url 读取，其中一处是首轮遗漏、被测试抓出）
- **实测**：v1 `POST /v1/requirements/parse` 由「必然 404」变为 **201** 并正确返回测试点——此前该接口实际不可用
- **未做**：第 3 点（删除 CaseMind 项目时的 ATP 数据联动）属 🔴 破坏性改动，待用户确认策略

**M1-3 导入桥增强（CaseMind → PILOT）**
- **来源回引查重**：`requirements`/`test_cases` 新增 `source_ref`（项目::来源类型::来源ID::指纹）；重复导入返回 `duplicate: true` + 既有条目，`allow_duplicate` 才继续——不再静默造重复数据
- **字段保留**：用例导入不再一律 `FUNCTIONAL` + 只塞来源标签，保留 `category/module`、`case_type`、`tags`
- **新增来源**：批次产物、XMind 产物、需求分析产物
- **跳过重新解析**：需求分析产物导入时预置测试点并置状态 `PARSED`，可直接生成用例
- **兼容**：SQLite 启动自动补列（实测本地历史库补列成功、数据保留）；MySQL 需 Alembic

**M1-4 深链互通**
- CaseMind → PILOT：结果页产物预览弹窗「送去 PILOT 执行」→ `/atp/cases?file=<产物名>`，TestCases 解析 URL 自动下钻
- PILOT → CaseMind：用例行「查看源文件」→ 按 `source_ref` 回跳 `/results?kind=&name=`
- 同轮修复：TestCases 引入 router hooks 后 SSR 冒烟缺 Router 上下文 → 冒烟补 `MemoryRouter`

**M1-5 任务中心统一**
- ATP 执行接入 `task_registry`（id 前缀 `atp-run-<run_id>`）：登记 → 逐条进度 → 终态
- **异常/取消路径同样结束任务**（`_mark_run_blocked` / 取消 / 启动前取消 / 无用例），否则浮窗永远停在「运行中」
- 登记失败只影响观测、绝不影响执行（有守门测试）
- 前端浮窗零改动即可显示（按 `project` 过滤，`kind` 不限）

**回归总览**：新增 `test_atp_m1.py`（17 项），后端全量 **745 passed**（基线 728）；前端构建通过、3 个 SSR 冒烟 PASS。

---

## [Unreleased] — 进行中

### 平台融合 M2-3 / M2-4 / M2-5 — M2 里程碑收尾（2026-09-20）

依据 `docs/平台融合与升级计划.md` M2（三条目均为 🟢）。M2 至此 6/6 全部完成。

**M2-3 共享登录会话（仅 DOM 侧）**
- **run 级登录态**：执行器按 `case_id == login_case_id` 识别登录用例；worker 成功后 `context.storage_state(path=...)` 落盘到 `outputs/aitestpilot/runs/{run_id}/storage_state.json`，同 run 其余 DOM 用例 `new_context(storage_state=...)` 复用——业务脚本不再各自写登录
- **凭证显式注入**：worker 新增 `credentials` 参数，仅登录用例把项目凭证作为全局变量 `CREDENTIALS` 注入脚本命名空间（与既有 `BASE_URL` 同机制）；未注入时脚本读 `CREDENTIALS` 显式 `NameError`，不静默变空值。凭证不写入脚本代码、不落 `run.env_json`
- **提示词配合**：`llm_generate_dom_script` 增 `has_credentials`——要求登录脚本写 `CREDENTIALS["username"]`/`["password"]`，禁止硬编码账号密码（手工端点与流水线两条生成路径都已接入）
- **作用域边界**：run 开始 `_prepare_storage_state` 清理残留文件（不跨 run 复用）；`login_case_id` 不在本次 `case_ids` 时降级 warn 且不注入凭证
- **前端**：项目卡片「测试环境」弹窗新增「登录用例」下拉（按项目拉用例列表，可留空＝每条用例各自登录）
- **回归**：`test_atp_m2_3.py`（7 项）；**真实端到端**（本地迷你站点：登录页 + 受保护页）验证 1 条登录用例 + 1 条业务用例（脚本内无登录逻辑）一次 run 全 PASSED，并附**反证**——关闭 `login_case_id` 后同一业务脚本 FAILED，证明确实生效而非碰巧通过

**M2-4 脚本可见、可编辑的审核 UI**
- **新端点**：`GET /api/atp/scripts/{id}`（code/engine/status/case_id/last_healed_at）+ `PUT /api/atp/scripts/{id}`（改代码）
- **校验**：按引擎复用审核同一份执行契约（DOM→`_validate_script_code`、SMOKE→`_validate_smoke_spec`），非法代码 400；DOM 路径自动剥 markdown 围栏（便于从聊天窗口粘贴）
- **安全边界**：保存即把脚本状态**回置 `GENERATED`**、用例回置 `SCRIPT_PENDING_REVIEW`——杜绝「改完代码仍算已审核」绕过执行闸门
- **前端**：`TestCases` 的「审核脚本」改为「查看并审核脚本」弹窗（`ScriptReviewDialog.jsx`），CodeMirror 6 展示/编辑（DOM 行号、SMOKE 按 JSON 高亮），支持「保存」与「保存并审核通过」
- **性能**：弹窗 `React.lazy` 懒加载，CodeMirror 独立 chunk（477 kB / gzip 161 kB），主包维持 593 kB——审核脚本时才下载
- **回归**：`test_atp_m2_4.py`（10 项）；前端生产构建 + 3 个 SSR 冒烟脚本通过

**M2-5 自愈链路接通（用真实动作轨迹）**
- **指纹来源**：复用执行可视化的 `_ActionRecorder` 轨迹——执行成功后按轨迹里的真实定位表达式（`locator(…)`/`get_by_*`）反向定位并采集多策略指纹，写入 `test_cases.selector_fingerprints_json` 与脚本行；仅采到非空指纹时写入，**绝不用空值覆盖既有数据**
- **匹配契约**：`primary_selector` 保存脚本原始定位表达式（新增 `build_from_locator_target(prefer_selector=False)`），与 `_extract_failed_selector` 从报错文本提取的字符串一致，`_find_fingerprint` 才能精确命中；候选选择器保持 `page.locator()` 可直接消费（供自愈 Layer 1 回退）
- **同轮修复真实缺陷**：`_extract_failed_selector` 原先会把 Playwright 错误头 `Locator.fill:` 里的动作名 **`fill`** 当成失效选择器返回 → 自愈永远匹配不到指纹、整条链路空转。现改为优先取「waiting for <表达式>」并加动作名黑名单
- **尽力而为**：元素已不在 DOM（前序步骤关掉的弹窗）返回 None；采集任何异常都吞掉，绝不影响执行结果
- **回归**：`test_atp_m2_5.py`（20 项，含端到端匹配契约与「空指纹不覆盖」）；真实端到端采到 `get_by_test_id('refresh-btn')`

**回归总览**：后端全量 **728 passed**（基线 691）；前端构建通过（主包体积无回归）；3 个 SSR 冒烟脚本 PASS。

---

## [Unreleased] — 进行中

### 平台融合 M2-6 — 页面感知脚本生成（2026-09-07）

冒烟三轮诊断：46 用例全部死在登录第一步 `Locator.fill: Timeout 30000ms — waiting for get_by_placeholder("请输入账号")`——脚本**盲猜选择器**（AI 从没见过被测系统真实 DOM），且试用站登录页在独立路由、入口页抓不到。用户同意新增 M2-6（提示：试用 URL 仅验证用，真实系统更复杂——先进登录页再进测试页）：

- **`backend/aitestpilot/page_snapshot.py`**：脚本生成前无头抓取被测系统真实页面结构，压缩为紧凑文本（≤4000 字符）注入脚本生成提示词——选择器/导航从「盲猜」变「看着真实 DOM 写」
  - 入口页有登录表单 → 直接抓（有凭证则启发式自动登录：提示词匹配用户名框/密码框/登录按钮，回车兜底）
  - 入口无登录表单 → 探测常见登录路径（`/login`、`/signin`、`/auth/login`…）——无凭证也抓登录页结构，修正登录选择器
  - 登录成功后跟踪菜单式导航链接（同源、相对 base 子树深度≤2、非 2xx 跳过、上限 8 页）——真实菜单/链接是脚本导航的路标
  - **尽力而为**：任何失败降级盲写模式 + warn 事件，绝不阻断流水线；SPA 导航按钮文本进快照但**不自动点击**（防误触发真实系统副作用）
  - 本地迷你站点实测全链路：入口登录页 → 自动登录 → 抓控制台 + 订单管理页（真实 placeholder/按钮/链接）
- **`llm_generate_dom_script`** 增 `page_context` 参数（流水线第 3 步抓一次、全流水线共用）；提示词追加快照段 + 「选择器与导航路径必须优先从快照选」约束 + 登录状态注记（登录失败明确告知「不要假设已登录」）
- **同轮附带修复**：① 流水线逐条脚本进度事件（原只报失败，39 条成功静默 2 小时 UI 如卡死）——「脚本生成中 12/48：xxx」→「脚本 12/48 ✓ xxx」；② `merge_run_env` base_url 尾斜杠归一化（配置 `…/v2/app/` + 脚本拼 `/login` → `//login` 路由漂移）
- **回归**：`test_atp_page_snapshot.py`（6 项：快照格式化/导航链接筛选含子路径部署/凭证键宽容匹配）+ `test_atp_m2_2.py` M2-6 两项（抓取事件+context 注入 / 失败降级不阻断）+ 尾斜杠 1 项；全量 **691 passed**

### 冒烟反馈二轮 — Base URL 迁入项目管理 + 执行过程可视化（2026-09-07）

用户实测反馈两条（Base URL 不该放设置页；执行时看不到 AI 在干什么）：

- **Base URL 迁入项目管理**：
  - `POST /api/projects` 新增 `base_url`——创建项目即写 `atp_projects`（best-effort，失败静默不影响 CaseMind 主流程）；`GET /api/projects` 只读增强附带 `base_url`/`env_configured`（失败回落原结构，红线内）
  - 前端新建项目弹窗 **Base URL 必填**（缺 scheme 自动补 `http://`）；项目卡片新增「测试环境」对话框（原设置页 TestEnvCard 全字段迁移：base_url/浏览器/无头/视口/超时/重试/凭证），**存量项目可随时补配或修改**，自动发现的项目同样可配
  - 设置页移除 TestEnvCard 入口，并修复其与 FeishuCard 的 `(list || []).map is not a function`（根因：`/api/projects` 返回 `{projects: [...]}` 信封而非数组）
  - 流水线前置校验与环境缺失提示同步改为「项目管理 → 项目卡片 → 测试环境」
- **执行过程可视化（AI 执行时能看到实际操作，重点 UI 功能测试）**：
  - Worker：`_ActionRecorder` page 包装代理拦截 `goto/click/fill/press/wait` 等动作与断言（locator 链式调用兼容；**输入值不落轨迹**，只记选择器——凭证安全边界），动作经 `flush()`（1s 节流）实时回传
  - Executor：注入 `report_actions` 回调（worker 在独立线程/事件循环，须由执行器提供）→ `report_run_actions` 独立 session 只向 `run.progress_json` 注入 `actions` 键（不覆盖其余进度字段、静默容错）——SSE 与 2s 轮询自然携带
  - 持久化：动作轨迹存 `TestResult.visual_diff_json["actions"]`（不新增列，规避 MySQL/Alembic 债）；**真实执行失败同样带回轨迹**（异常对象携带 `_atp_actions`）；Smoke 模式将步骤结果映射为同一动作形态
  - `GET /api/atp/runs/{id}/results` 暴露 `actions`；前端执行页：运行中卡片显示「AI 正在执行的操作（实时）」滚动流，结果详情可展开完整动作轨迹（时间戳 + 动作 + 目标）
- **回归测试**：新增 `backend/tests/test_atp_execution_visibility.py`（13 项：page 包装/链式断言/失败带回/实时回写只注入 actions 键/executor 持久化/smoke 映射/results 端点/upsert 与 enrich）；存量 3 处 worker stub 补 `report_actions` 形参；全量 **682 passed**；前端生产构建通过

### 平台融合 M2-2 — 批量流水线：需求一键直达执行（2026-09-07）

依据 `docs/平台融合与升级计划.md` M2-2（🟢，全自动模式 🔴 已过会：默认开启、可手动关闭）：

- **流水线 API**：新增 `backend/api/atp_routes/routes_pipeline.py`——`POST /api/atp/pipeline/run-from-requirement`（参数 `requirement_id`/`case_filter`/`auto_approve_cases`/`auto_approve_scripts`/`execution_mode`）四步直通：**解析（已有测试点跳过）→ 批量生成用例 → 批量生成脚本 → 创建 run 入队执行**；`GET /pipeline/{id}` 轮询快照 + `GET /pipeline/{id}/events` SSE 推流
- **审核语义**：`auto_approve_*` **默认 True**（全自动）；关闭后停在 `WAITING_CASE_REVIEW` / `WAITING_SCRIPT_REVIEW` 审核门，`POST /pipeline/{id}/approve-cases` / `approve-scripts` 批量续跑（`approve_all` 或子集勾选，语义与 `/scripts/{id}/approve` 一致：脚本 APPROVED + 用例 READY）。同一需求进行中流水线 409 防重
- **失败语义**：单条脚本生成/校验失败 → warn 事件 + 跳过该用例（不断链）；全部脚本失败或无可执行用例 → 流水线 FAILED 且不入队；解析失败同样 FAILED 且不误改需求状态
- **提示词复用**：从 routes_requirements/routes_cases 抽出 `llm_parse_requirement` / `llm_generate_cases` / `llm_generate_dom_script` 供流水线与手工端点共用（同一份提示词，原端点行为不变）
- **run 创建**：`triggered_by="pipeline"`、`env_json="{}"`（M2-1 执行器注入项目环境，凭证不落 run）；同一需求重复流水线 case_id 编号接续防撞号
- **前端**：需求页每行新增「一键执行」→ 选项卡（完整脚本/Smoke 快验 + 两个自动审核开关，默认全开）→ 进度面板（四步进度条、事件流、run 提示）→ 审核门确认卡（用例/脚本批量勾选、全选/清空）
- **回归测试**：`backend/tests/test_atp_m2_2.py`（12 项：全自动直通、解析跳过、手动双审核门与批量续跑、409/400/404、脚本校验失败 FAILED、SMOKE 引擎、case_filter、SSE、case_id 偏移）；全量 666 passed
- **冒烟反馈修复（同日实测一轮 46 用例全灭后）**：① `run-from-requirement` 增加**启动前置校验**——项目未配置测试环境 Base URL 直接 400（原本会烧完全部脚本生成 + 24 分钟执行才在 `ERR_CONNECTION_REFUSED` 上全灭），前端选项卡同步橙色警示并禁用启动按钮；② 修复 LLM 脚本顶层硬编码 `BASE_URL` 覆盖执行环境注入的问题（46 个脚本里 40 个自带 `localhost:3000`，配置了 base_url 也白配）——worker 在 `exec` 后重设 `namespace["BASE_URL"]`（函数体运行时才读全局变量；仅当环境配置了真实 base_url 时接管），生成提示词补「不要定义 BASE_URL」；③ 新增 `GET /api/atp/pipeline?project_id=/requirement_id=` 列表端点 + 前端进入页面自动恢复跟踪进行中/待审核流水线。回归新增 3 项（无配置拒启且零 LLM 调用、worker 接管/保留语义、列表过滤），全量 **669 passed**

### 平台融合 M2-1 — 项目环境配置（URL 一等化）（2026-09-07）

依据 `docs/平台融合与升级计划.md` M2-1（🟢）：

- **数据模型**：`atp_projects` 扩展为项目环境配置表——`project_name`（CaseMind 项目名关联键）、`browser`、`headless`、`viewport_w/h`、`timeout_seconds`、`max_retries`、`credentials_json`（🔴 经用户确认**明文存储**）、`login_case_id`（M2-3 消费）。SQLite 启动自动补列兼容旧库；MySQL 需 Alembic migration（不自动跑）
- **环境注入**：新增 `backend/aitestpilot/project_env.py`；执行器在 `execute_run` 开头按项目名加载配置并合并进 run env（run 显式单次值逐键优先；`headless=false` 不会被覆盖）。**所有 run 创建路径**（执行表单 / AI 对话 / CI / v1 API）共用这一条注入路径——chat/CI 创建的 run 不再对 `about:blank` 执行。凭证/登录用例仅执行时注入 Worker，不写入 `run.env_json`（执行记录与回放不落凭证）
- **Worker**：`db_worker` 消费 env 的 `headless`（原硬编码 `True`）与 `timeout_seconds`（脚本超时可配，非法值回落默认 30s）
- **API**：`GET /api/atp/project-env?project_id=`（未配置返回默认值）、`PUT /api/atp/project-env`（upsert，browser 白名单 chromium/firefox/webkit，数值边界校验，凭证接受 dict 或 JSON 字符串）
- **前端**：设置页新增「测试环境」卡（CaseMind 项目下拉 + Base URL/浏览器/headless/视口/超时/重试/凭证明文编辑；受 ATP 总开关门控）
- **回归测试**：`backend/tests/test_atp_m2_1.py`（15 项：API roundtrip/校验、merge 语义、执行器注入、Worker env 消费、SQLite 自动补列）；全量 654 passed

### 平台融合 M0 — 快速修复与安全准备（2026-09-07）

依据 `docs/平台融合与升级计划.md` M0 落地，全部为 🟢/已确认项：

- **M0-1** `routes_reports.py`：报告详情缺失时补 `HTTPException` import，500 → 404；移除前端未调用的 `comparison` / `report-trends` 两个硬编码 stub 端点（前端死引用一并清理，M4-4 实装时重建）
- **M0-2** webhook：`run.completed` payload 现在携带 `report_url`（`_generate_report` 返回报告对象并传入通知）；`notify_coverage_drop` 原先无调用方，现接入执行收尾——需求映射率较上次报告下降 ≥10 个百分点时回调 `coverage.dropped`
- **M0-3** `/api/atp/import/sources` 新增 `target=requirement|case` 过滤参数：需求导入弹窗不再列出选了必 400 的 legacy_cases/legacy_xmind；来源读取失败不再静默吞错，逐项以 `errors` 返回并在前端弹窗内警示
- **M0-4** 🔴 经用户确认的默认值变更：`enable_atp_self_healing` / `enable_atp_bug_clustering` / `enable_atp_root_cause` / `enable_atp_risk_driven` / `enable_atp_api_platform` 默认改为 **True**（M2-M4 链路依赖；执行完成后可能额外调 LLM、外发 webhook）。`enable_atp_dual_mode` / `enable_atp_session_replay` / `enable_atp_ci_integration` 及总开关 `enable_aitestpilot` 保持默认关。已有部署不受影响（features.json 显式值优先）

### DB Migration M2 — P0 核心表迁移

**状态**：待开始（从 `feat/db-migration-m1` 分支继续）

**范围**：
- 重写 `backend/core/kp_store.py`：保留函数签名，内部改 DB；新增 `replace_chunks()` 接口根治并发写丢失
- 改 `backend/agents/knowledge_extractor.py`：`load_all → merge_kps → save_all` 替换为 `replace_chunks`
- 重写 `backend/core/vector_store.py` 的 `_load` / `_save`：`.meta.jsonl` 改读写 `vector_chunks` 表
- 创建 `scripts/migrate_json_to_db.py`：导入 P0 五张表（projects/sequences/knowledge_points/kp_extraction_cache/vector_chunks）

**验收**：8-thread 并发取号无重号；dev 项目前端能看到 KP；现有测试全绿

### DB Migration M3 — P1 冲突/反馈/文件索引/历史资产

**范围**：重写 `conflict_store` / `feedback_store` / `file_index` / `folders` / `legacy_store`（7 类实体）

### DB Migration M4 — P2 元数据/版本/构建日志 + 前端迁移按钮

**范围**：重写 `project.py` / `memory_version_service` / `build_log_service`；前端加"迁移历史 JSON"按钮

### DB Migration M5 — 清理

**范围**：删除死代码、更新 README、可选导出脚本

### 后续数据库计划（按优先级）

1. 文件索引与源文件夹：`file_index`、`source_folders`
2. 历史用例、XMind、反哺候选：`legacy_*`、`inferred_kps`
3. 记忆版本与构建日志：`memory_versions`、`build_logs`
4. 向量元数据与抽取缓存：`vector_chunks`、`kp_extraction_cache`

**迁移策略**：`dry-run → 项目级 JSON 备份 → 导入 → 校验 → 删除源 JSON`，不保留长期双写

### AI 对话思考过程流式展示

**状态**：待实施（方案已设计，见 `docs/CHANGELOG.md` 该条目）

**目标**：实现 AI 思考过程实时逐行展示 + 答案打字机流式输出

**当前问题**：
- 非流式：必须等 LLM 完整响应返回后才一次性渲染
- UI 简陋：仅一个折叠 `<pre>` 块
- 模式覆盖不全：只有 `qa`/`chat` 模式解析 thinking
- 流式开关未接线

**方案要点**：
- 后端：`/api/query/stream` SSE 端点，调用 LLM `stream=True`
- 前端：`Chat.jsx` 新增 `ThinkingBlock` 组件（折叠 + 脉冲动画 + 耗时）
- 所有模式（qa/chat/testcase/xmind/req_analysis）统一解析 thinking 标签

---

## [0.6.0] — 2026-07-01 · DB Migration M1 基础设施

### 背景

CaseMind 所有业务条目存在 `memory/<project>/*.json` 里，存在三个问题：
1. **并发写不安全**：`knowledge_points.json` 读全量→修改→写回模式，多 worker 同时跑会丢条目
2. **跨条目查询要全量加载**：按模块/类型过滤都得整个 JSON 读进内存再 Python 过滤
3. **关系一致性靠约定**：`inferred_kps.promoted_kp_id`、`conflicts` 指向两条 KP，无数据库级约束

**目标**：引入 SQLite + SQLAlchemy 2.x + Alembic，所有结构化业务条目迁到 `memory/casemind.db`

**关键约束**：
- 数据库：SQLite（零运维，单文件），SQLAlchemy 抽象后未来可换 MySQL/PG
- 范围：只迁业务条目
- 过渡：一次性导入 + 备份原 JSON（不做双写）

### 新增文件（8 个）

| 文件 | 作用 |
|------|------|
| `backend/db/__init__.py` | 导出 Base / session_scope / get_session / init_engine / ensure_schema |
| `backend/db/session.py` | Engine 单例 + SQLite PRAGMA（WAL / foreign_keys / busy_timeout=5000）+ `session_scope()` + `ensure_schema()` |
| `backend/db/models.py` | 20 张业务表 ORM 定义 |
| `backend/db/alembic.ini` | Alembic 配置（纯 ASCII，避免 Windows GBK 解码报错） |
| `backend/db/migrations/__init__.py` | `_has_migrations()` 判断走 alembic 还是 create_all 兜底 |
| `backend/db/migrations/env.py` | Alembic 环境入口（故意不调用 `logging.config.fileConfig`） |
| `backend/db/migrations/script.py.mako` | 新 revision 模板 |
| `backend/db/migrations/versions/20260701_1012_151cd1fec0de_initial_schema.py` | 首个 migration，21 张表（20 业务 + alembic_version） |

### 修改文件（4 处）

| 文件 | 改动 |
|------|------|
| `backend/requirements.txt` | 加 `SQLAlchemy==2.0.36` + `alembic==1.13.3` |
| `backend/main.py` | 顶部加 `init_engine(); ensure_schema()` |
| `backend/tests/conftest.py` | `tmp_settings` fixture 注入 in-memory SQLite engine（StaticPool + PRAGMA foreign_keys=ON） |
| `backend/tests/test_db_schema.py` | 新增 9 个测试 |

### Schema 设计

**P0 核心（5 张）**：`projects` / `sequences` / `knowledge_points` / `kp_extraction_cache` / `vector_chunks`

**P1（12 张）**：`conflicts` / `feedback` / `file_index` / `source_folders` / `legacy_case_files` / `legacy_cases` / `legacy_xmind_files` / `legacy_xmind_trees` / `inferred_kps` / `legacy_column_mappings` / `legacy_style_profiles`

**P2（4 张）**：`memory_versions` / `build_logs` / `build_log_lines` / `global_settings`

**设计要点**：
- 所有业务表带 `project VARCHAR(64)` + FK 到 `projects`（`ON DELETE CASCADE`）
- 过滤/连接键拆独立列；Pydantic 嵌套结构整体存 JSON 列
- 关键索引：`ix_kp_project_chunk`、`ix_kp_project_module_type`、`ix_conflict_kp_a/b`、`ix_inferred_status`、`ix_memver_current` 等

### 验证结果

- ✅ 全量 pytest 零回归：451 passed, 1 skipped, 0 failed
- ✅ 启动模拟：`memory/casemind.db` 生成成功，21 张表齐全
- ✅ FK CASCADE 生效
- ✅ StaticPool 多线程共享连接
- ✅ JSON 列 unicode roundtrip 正常

### 新增测试（9 个）

| 测试 | 验证内容 |
|------|---------|
| `test_all_tables_created_by_create_all` | create_all 铺齐 20 张业务表 |
| `test_alembic_migration_produces_same_tables` | alembic upgrade head 与 create_all 一致 |
| `test_session_scope_commits_on_success` | 正常路径 commit |
| `test_session_scope_rolls_back_on_exception` | 异常路径 rollback |
| `test_foreign_key_cascade` | ON DELETE CASCADE 生效 |
| `test_static_pool_shares_connection_across_threads` | 4 线程并发写读一致 |
| `test_json_column_roundtrip` | JSON 列存中文/嵌套结构 |
| `test_ensure_schema_is_idempotent` | 反复调用无副作用 |
| `test_pragma_foreign_keys_on` | PRAGMA 校验 |

### 踩坑记录

1. **Alembic 的 `logging.config.fileConfig` 污染 pytest caplog**：`disable_existing_loggers=True` 会把 `backend.core.*` 的 logger 全部禁掉。修法：`env.py` 删掉 `fileConfig` 调用
2. **`alembic.ini` 不能含非 ASCII 字符**：Windows 上 configparser 走 GBK 解码，中文注释会 `UnicodeDecodeError`。全文改成英文注释
3. **in-memory engine 不会自动开 `foreign_keys`**：生产 engine 有 `@event.listens_for` 设 PRAGMA，测试 engine 需手动加同样监听
4. **Windows 没 `/tmp`**：用 `D:/CaseMind/_bootstrap.db` 这种绝对 Windows 路径

### 当前状态

- 业务代码零改动：所有 `backend/core/*_store.py` 还在读写 JSON
- 测试全绿：M1 是纯加法，删掉 `backend/db/` 目录 + revert 三处小改就完全回退
- 可开机运行：跑 `python run.py` 会生成 `memory/casemind.db`，但没数据；应用行为跟之前完全一样

### 恢复工作指引

```bash
cd D:/CaseMind
git checkout feat/db-migration-m1
git status
git diff --cached
git commit -m "feat(db): M1 基础设施 - SQLite + SQLAlchemy + Alembic + ORM 骨架"
.venv/Scripts/python.exe -m pytest backend/tests -q
```

### 关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 数据库 | SQLite | 零运维；MySQL 本地要装服务 |
| ORM | SQLAlchemy 2.x 同步 | 现有 routes 全是同步 |
| Schema 迁移 | Alembic（从 M1 起用） | `create_all` 不可逆 |
| 项目隔离 | `project: VARCHAR(64)` + FK | 兼容现有 `store(project, str, ...)` |
| 序号表 | 统一 `sequences(project, name, next_value)` | KP/conflict/feedback/build 都用 |
| 过渡方式 | 直接重写 store 模块（不双后端） | 双后端长期残留 if/else |
| 启动迁移 | 不自动导入；打 warning + 前端按钮触发 | 数据迁移不可逆，必须用户明确触发 |
| 备份方式 | 子文件级：只复制 `*.json` 到 `_legacy_backup_<date>/` | 整目录改名会带走 memory.md 等要继续用的文件 |

---

## [0.5.0] — 2026-05-27 · 功能增强

### 增量分析

**目标**：智能跳过已分析过的用例和 XMind 节点，只处理新增或内容有变化的项

**核心机制**：
- 为每个用例/XMind 节点计算 SHA256 内容指纹
- 缓存位置：`memory/<project>/legacy/analysis_cache.json`
- 跨会话持久化，对用户透明

**费用对比**：

| 场景 | 完整分析 | 增量分析 | 节省 |
|------|---------|---------|------|
| 首次分析（364 用例+649 节点） | $5.70 | $5.70 | 0% |
| 添加 10 个新用例 | $5.70 | $0.16 | 97% |
| 修改 5 个用例 | $5.70 | $0.08 | 99% |
| 无变化重复运行 | $5.70 | $0.00 | 100% |

**涉及文件**：
- `backend/core/legacy/analysis_cache.py` — 缓存管理（加载/保存/指纹计算/增量过滤）
- `backend/agents/legacy_analyzer/stage2_extract.py` — 接收 `incremental` 参数
- `frontend/src/pages/Folders.jsx` — "增量分析（推荐）"复选框

**注意**：优化 prompt 后需清空缓存重新全量分析；"跳过 LLM"启用时增量分析自动失效

### API 费用优化

**优化 1：增大批次大小**

| 配置 | 优化前 | 优化后 | 提升 |
|------|--------|--------|------|
| `CASE_BATCH_SIZE` | 8 | 25 | 3× |
| `LEAF_BATCH_SIZE` | 20 | 50 | 2.5× |

- LLM 调用：~79 次 → ~28 次（节省 65%）
- 费用：$5.70 → ~$2.00

**优化 2：跳过 LLM（省费模式）**

- 前端添加"跳过 LLM（省费模式）"复选框
- 仅更新风格画像，不进行信号抽取
- 费用：$0.00（100% 节省）

**成本对比**：

| 模式 | LLM 调用 | 费用 | 节省 |
|------|---------|------|------|
| 优化前 | ~79 次 | $5.70 | 0% |
| 优化后（正常） | ~28 次 | $2.00 | 65% |
| 优化后（省费） | 0 次 | $0.00 | 100% |
| +便宜模型 | ~28 次 | $0.13 | 98% |

**涉及文件**：`backend/agents/legacy_analyzer/stage2_extract.py`、`frontend/src/pages/Folders.jsx`

### 飞书集成（离线骨架）

**状态**：凭据未就绪，离线骨架已落地

| 模块 | 路径 | 说明 |
|------|------|------|
| 总开关 | `backend/config.py` → `Features.enable_feishu_integration` | 写入 `memory/_global/features.json` |
| 项目级配置 | `memory/<project>/feishu.json` | 凭据 + 7 个子功能开关 |
| 加密层 | `backend/integrations/feishu/config.py` | Fernet 对称加密 |
| 客户端 | `backend/integrations/feishu/client.py` | Protocol + Mock + Lark stub |
| Webhook | `backend/integrations/feishu/webhook.py` | 签名校验 / challenge / 事件去重 |
| 卡片模板 | `backend/integrations/feishu/cards.py` | 通知 / 告警 / 反哺审核 / IM 模式 |
| 业务编排 | `backend/services/feishu_sync_service.py` | F1 导入 + F8 导出 |
| 路由 | `backend/api/routes_feishu.py` | 双层守卫（总开关 + 项目级 + 子功能） |
| 前端 | `frontend/src/pages/Settings.jsx` | 项目级配置面板 |
| 测试 | `backend/tests/test_feishu_*.py` | 25 case 全绿，不依赖凭据 |

**Mock → Lark 切换**：`get_client(project)` 在 `app_id` 为空时返回 Mock，非空返回 Lark；业务代码只依赖 `FeishuClient` Protocol，凭据就绪后无需改业务

**待办**：F2 文档变更订阅、F9 IM 多模式桥接、secret 迁移脚本、F3/F4/F6 钩子接入

### 平台框架全面分析

**报告日期**：2026-05-13

**已确认达到的功能**：
- ✅ 历史用例可通过 @提及机制注入 prompt（支持 Excel 和 XMind，40000 字符限制）
- ✅ 历史用例可作为风格参考（Few-shot 注入 + 四级匹配策略 + 风格画像约束）
- ✅ 五阶段分析可反哺知识库（提取隐性规则 → 人工审核 → 合入 KP 库）

**未达到的功能**：
- ❌ 历史用例不会自动进入 Memory（需手动运行五阶段分析）
- ❌ @提及不参与向量检索（需用户手动指定文件）
- ❌ Few-shot 匹配不支持语义相似度
- ❌ 风格画像不支持增量更新

**技术债务**：
- 循环导入：`routes_settings` 反向引用 `backend.services`
- 硬编码：多处 LIMIT=3、MAX_HISTORY_TURNS=12 应改为配置项
- 错误处理不一致：部分返回 None、部分抛异常、部分返回空列表
- 测试覆盖率低

---

## [0.4.0] — 2026-05-14 · 进度控制与 UX 优化

### Memory 构建进度控制

**功能**：为"构建 AI 记忆"添加进度可视化和控制能力

**API 端点**：
| 方法 | 端点 | 功能 |
|------|------|------|
| GET | `/api/memory/build/progress?project=` | 获取构建进度 |
| POST | `/api/memory/build/pause?project=` | 暂停构建 |
| POST | `/api/memory/build/resume?project=` | 继续构建 |
| POST | `/api/memory/build/cancel?project=` | 取消构建 |

**构建步骤（7 步）**：
1. 扫描文件夹
2. 检测删除文件
3. 处理新增/变更文件（最耗时）
4. 保存文件索引
5. 合成 memory.md
6. 生成 prompt
7. 知识抽取（可选）

**安全机制**：
- 取消构建不影响已有 memory（保留已生成的 memory.md 和 prompt）
- 构建前自动创建版本快照，取消后可恢复
- 增量模式下未处理的文件保持原样

**状态**：`idle` / `running` / `paused` / `cancelled` / `completed` / `error`

**涉及文件**：
- `backend/agents/memory_progress_tracker.py` — 进度跟踪器
- `backend/api/routes.py` — 4 个 API 端点
- `backend/agents/memory_agent.py` — 集成进度跟踪
- `frontend/src/pages/Memory.jsx` — 进度 UI 和控制按钮

### 全局进度浮窗

**问题**：五阶段分析和 AI 记忆构建的进度弹窗只在当前页面显示，切换页面后消失

**方案**：
- 创建全局进度浮窗组件 `GlobalProgress.jsx`
- 在 `App.jsx` 中集成，无论切换到哪个页面都会持续显示
- 自动检测并显示正在进行的任务（五阶段分析或 AI 记忆构建）

### @文件功能优化

**问题**：只能在输入文字之前 @，不能在文字中间 @

**修复后**：支持在文字任意位置 @提及文件

### 全局页面定位

**问题**：每次刷新页面都回到"项目管理"首页

**方案**：使用 localStorage 持久化当前页面状态，刷新后自动恢复

**涉及文件**：`frontend/src/App.jsx`

### 页面定位（标签页级别）

**问题**：刷新页面后跳回"需求文档"标签

**方案**：localStorage 持久化标签页状态 + 滚动位置

### 已分析标记功能

**需求**：为已运行过五阶段分析的 XMind 和用例文件打标记

**实现**：
- Schema 层：`LegacyCaseFile` 和 `LegacyXMindFile` 添加 `analyzed` 字段
- 五阶段分析完成后自动标记
- 前端显示"已分析"标签

**涉及文件**：`backend/schemas/legacy_case.py`、`frontend/src/pages/Folders.jsx`

### 用例和 XMind 显示优化

**用例表格**：点击文件行弹出模态对话框显示所有用例（替代行内展开）

**XMind 显示**：默认折叠所有分支，添加一键展开/折叠功能，支持手动展开部分节点

### 五阶段分析状态持久化修复

**问题**：进行五阶段分析时刷新页面，进度条和控制按钮消失，后端分析仍在运行但前端无法控制

**根因**：进度状态仅保存在组件 state 中，刷新后丢失

**修复**：
- 使用 localStorage 保存进度状态（有效期 1 小时）
- 组件挂载时检查 localStorage 恢复进度
- 向后端查询最新状态，如仍在运行启动轮询
- 添加状态指示：🟢 后台运行中 / 🟡 已暂停

---

## [0.3.0] — 2026-05-13 · 历史资产与五阶段分析

### 五阶段分析进度控制

**功能**：为"运行五阶段分析"添加进度可视化和控制

**API 端点**：
| 方法 | 端点 | 功能 |
|------|------|------|
| GET | `/api/legacy/analyze/progress?project=` | 获取分析进度 |
| POST | `/api/legacy/analyze/pause?project=` | 暂停分析 |
| POST | `/api/legacy/analyze/resume?project=` | 继续分析 |
| POST | `/api/legacy/analyze/cancel?project=` | 取消分析 |

**五阶段**：
1. 标准化数据（加载用例和 XMind）
2. 信号抽取（LLM，最耗时）
3. 计算风格画像
4. 聚合信号
5. 生成反哺候选

**状态**：`idle` / `running` / `paused` / `cancelled` / `completed` / `error`

**涉及文件**：
- `backend/agents/legacy_analyzer/progress_tracker.py` — 进度跟踪器
- `backend/agents/legacy_analyzer/runner.py` — 集成进度跟踪
- `backend/agents/legacy_analyzer/stage2_extract.py` — 支持暂停/取消检查
- `backend/api/routes_legacy.py` — 进度控制 API
- `frontend/src/pages/Folders.jsx` — 进度 UI 和控制按钮

**安全机制**：分析进行中按钮禁用；取消需二次确认；暂停在批次完成后生效

### 列映射管理修复

**问题**：上传 Excel 后点击"列映射管理"显示"尚无任何列映射记录"

**根因**：后端未保存自动推断的列映射（`backend/services/legacy_service.py` 第 125-147 行）

**修复**：自动推断的列映射同步保存到 `legacy_column_mappings` 存储

### Excel 用例导入修复

**问题**：
1. 步骤和预期数量不一致时按较短对齐，导致内容丢失
2. 预期结果对齐到步骤前几步而非最后几步

**修复**：
- 移除不必要的警告提示
- 完整保存所有数据（不截断）
- 预期结果对齐到步骤最后几步

**涉及文件**：`backend/core/legacy/excel_parser.py`

### Batch 状态同步修复

**问题**：XMind/测试用例生成完成后，AI 对话页面和输出与导出页面状态不一致

**根因**：Chat 页面通过 WebSocket 接收流式事件更新本地缓存 manifest；输出页面从磁盘读取最新 manifest.json。刷新后 Chat 页面的 localStorage 可能包含旧的累积状态

**修复**：统一从磁盘 manifest.json 读取最终状态

### 增量分析缓存迁移

**项目**：投放管理平台（2026-05-13）
- 反哺候选总数：973 个
- 迁移状态：成功

---

## [0.2.0] — 2026-05-12 · 核心功能模块

### Memory 系统

**组成**：
- `MemoryAgent` — 增量文档索引与摘要
- `VectorStore` — FAISS 向量检索
- `HybridRetriever` — BM25 + 向量混合检索（RRF 融合）
- `KP Store` — 结构化知识库

**关键设计**（详见 `design/01_knowledge_extraction.md`）：
- 原子级知识点（KnowledgePoint），测试导向，可独立检索
- 文档摘要 LLM 调用 `prompts/per_doc.txt`，落盘 `memory/<project>/per_doc/<hash>.md`
- 全局索引合成为 `memory.md`（INDEX 风格）
- 分片：`chunk_text(text, source, size=800, overlap=120)`

### 混合检索（详见 `design/02_hybrid_retrieval.md`）

`BM25(jieba) + FAISS + RRF 融合 + 元数据过滤 + 多 namespace`

### 用例生成流水线（详见 `design/03_case_gen_pipeline.md`）

**4 步 Agent 流水线**：切片 → 并行生成 → 合并去重 → 质量校验

**历史用例作为风格参考**：
- Few-shot 示例注入（同模块匹配，四级策略：module+sub_item+stage → module+sub_item → module → 任意）
- 风格画像约束（步骤数、动词、标题格式）
- 通过 `enable_legacy_style_reference` feature flag 控制

**@提及机制**：
- 前端识别 @ 提及 → 调用 API 渲染内容为 prompt 文本 → 注入到 QueryAgent system prompt
- 支持历史用例和历史 XMind
- 最多 40000 字符

### 覆盖率度量（详见 `design/04_coverage_metric.md`）

用 `KnowledgePoint` 作为覆盖单位，输出 `coverage_report.md`

### 历史用例 / XMind 资产模块（详见 `design/06_legacy_assets.md`）

**两大用途**：
1. **反哺隐性规则**（reverse）：`InferredKnowledgePoint` → Memory "反哺审核"队列 → 人工 accept → KP 库
2. **正向风格/few-shot 注入**（forward）：用例生成 Step2 把同模块历史用例作为 few-shot

**Feature Flags**（默认关闭）：
- `enable_legacy_style_reference`
- `enable_legacy_inference_auto_accept`（高风险）

### API 变更清单（详见 `design/05_api_changes.md`）

新增依赖：`rank-bm25==0.2.2`、`jieba==0.42.1`

---

## [0.1.0] — 2026-05 · 平台基础

### 平台核心模块

```
CaseMind 平台
├── 记忆系统（Memory）— 增量文档索引、向量检索、知识库
├── 历史资产系统（Legacy）— Excel 用例解析、XMind 解析、风格画像、反哺候选
├── AI 对话系统（Query）— RAG 问答、@提及注入、多模式支持
├── 用例生成流水线（CaseGen）— 需求切分、并行生成、合并去重、校验
└── 历史分析系统（LegacyAnalyzer）— 五阶段分析、信号抽取、反哺
```

### 当前状态（2026-07-13）

**已完成**：
- 核心持久化已完成 SQLite 改造：知识点、冲突、反馈均通过 SQLAlchemy 读写
- `knowledge_points`、`conflicts`、`feedback` 身份改为 `(project, id)`
- JSON→SQLite 导入：5 个项目共导入 8,311 个知识点、15 条冲突
- AITestPilot 的 ORM 已按实际路由字段修复，完整流程验证通过

**验证记录**：
- 后端测试：`452 passed, 1 skipped`
- 前端生产构建：通过
- 本地服务：后端 `8900`、前端 `5174`、Vite `/api` 代理均已验证

### 关键文件清单

**DB 层**：
- `D:\CaseMind\backend\db\models.py` — ORM 表的真值定义
- `D:\CaseMind\backend\db\session.py` — 连接生命周期总闸

**待改造（M2 优先）**：
- `D:\CaseMind\backend\core\kp_store.py` — `replace_chunks` 是关键新接口
- `D:\CaseMind\scripts\migrate_json_to_db.py` — 幂等、dry-run、子文件级备份

**测试**：
- `D:\CaseMind\backend\tests\conftest.py` — in-memory engine 注入是"测试零改动"承诺的兑现点

---

## 附：完整 ORM 表清单

```
P0 核心
├─ projects(project PK, created_at, owner, password_hash)
├─ sequences(project+name PK, next_value)
├─ knowledge_points(kp_id PK, project FK, type, content, module,
│                   source_file, source_chunk_id, edited_by_user, orphan,
│                   aliases JSON, source JSON, extra JSON, ...)
├─ kp_extraction_cache(project+chunk_id PK, content_hash, payload JSON, error_payload JSON)
└─ vector_chunks(project+namespace+chunk_id PK, row_index, text, source,
                 chunk_index, version, metadata JSON)

P1
├─ conflicts(conflict_id PK, project FK, kp_id_a, kp_id_b, type, severity,
│            resolution, payload JSON, ...)
├─ feedback(feedback_id PK, project FK, target_type, target_id, kind,
│           payload JSON, ...)
├─ file_index(project+path PK, size, mtime, hash, ingested_at, summary_path)
├─ source_folders(project+path PK)
├─ legacy_case_files(project+file_id PK, name, ext, size, mtime,
│                    uploaded_at, case_count, analyzed, payload JSON)
├─ legacy_cases(project+file_id+case_idx PK, case_id, module, sub_item,
│               priority, source_row, payload JSON)
├─ legacy_xmind_files(project+file_id PK, name, ext, size, mtime, node_count, analyzed)
├─ legacy_xmind_trees(project+file_id PK, tree JSON)
├─ inferred_kps(project+inferred_id PK, type, module, review_status,
│               confidence, promoted_kp_id, payload JSON, ...)
├─ legacy_column_mappings(project PK, payload JSON)
└─ legacy_style_profiles(project PK, generated_at, payload JSON)

P2
├─ memory_versions(project+version_id PK, created_at, source, summary, is_current, payload JSON)
├─ build_logs(project+build_id PK, started_at, finished_at, status, type, summary, version_id, payload JSON)
├─ build_log_lines(project+build_id+seq PK, logged_at, line)
└─ global_settings(key PK, value JSON, updated_at)
```

## 2026-09-21 — M0–M4 全量测试验收（本轮新增）

- **执行范围**：M0–M4 平台融合全量 + CaseMind 基础非回归，共 108 条用例，**108 通过 / 0 失败 / 0 阻塞 / 0 未执行**。
- **回归基线**：后端 pytest 832 → **840 passed**（新增 8 条）；前端 build 通过；SSR 3/3。
- **修复 DEF-01（P0）**：项目密码守卫可被写接口请求体绕过——`project_access_guard` 现在对 `/api/atp/*` 的 POST/PUT/PATCH 在 JSON 且体积受限时读取体内项目，绕过路径改为 403。
- **修复 DEF-02（P1）**：复验/回归 run 未继承用例引擎——`_resolve_execution_mode` 现先尊重用例自身的 `execution_engine`，SMOKE 用例在默认 full 的 run 下仍走 smoke 引擎。
- **新增回归测试**：`test_atp_m1_round2.py`（4 条，守卫）与 `test_atp_m2_5.py`（4 条，引擎选路）。
- **真实 DOM 验收**：M2-3 共享登录会话（2/2 通过，生成 storage_state）；M2-5 动作轨迹向实体元素写回 3 条指纹。
- **真实 Bug 闭环**：越权缺陷→FAILED→自动 Bug→复验失败 REOPENED→修复后复验全 PASS 自动 CLOSED。
- **Webhook 真实验证**：`run.completed`、`bug.updated`、`bug.reopened` 收到且 HMAC 签名全部验证通过。
- **修复 DEF-03（P1）**：虚拟上传目录不参与记忆构建与 RAG 检索——`MemoryAgent.scan()/build()` 现把 `uploads://<项目>` 的 DB 上传文档纳入索引（元数据 + 内容），新增 `parse_bytes` 从字节流解析文档；真实验证上传→构建→AI 问答能命中文档内容。
- **产物**：`docs/M0-M4_全量测试执行报告_2026-09-21.md`、`outputs/测试计划/M0-M4全量测试用例_2026-09-21.xlsx`（已回填）。
