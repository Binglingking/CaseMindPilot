# CaseMindPilot

CaseMindPilot 是 CaseMind 的本地升级版，包含需求记忆、测试用例生成、历史用例分析、AI 对话和 AITestPilot 自动化测试模块。

## 本地启动

### 方式一：双击脚本（推荐，无需 PyCharm）

- **启动**：双击 `start.bat`。自动使用项目内置 `.venv`，拉起后端 8900 + 前端 5174，并自动打开浏览器。
- **停止**：双击 `stop.bat`。只结束后台服务进程树（记录在 `.casemindpilot.runtime.json`），不会误杀碰巧占用端口的其他程序。
- 脚本出错时窗口会保留并显示错误信息，不会一闪而过；看到原因后按任意键即可关闭。

常用参数（可配合终端使用）：`start.bat --no-browser` 不自动开浏览器、`--no-reload` 关闭后端热重载、`--lan` 允许局域网访问。
如需脚本结束时不暂停（例如被其他程序调用），设置环境变量 `CASEMIND_NO_PAUSE=1`。

### 方式二：命令行

在 PowerShell 中运行：

```powershell
cd D:\CaseMindPilot
.\start.bat --no-browser
```

或直接运行：

```powershell
.\.venv\Scripts\python.exe run.py
```

- 前端：`http://127.0.0.1:5174`
- 后端：`http://127.0.0.1:8900`
- 停止服务：双击 `stop.bat`（等价于 `python stop.py`）

首次启动会创建 Python 虚拟环境并安装后端和前端依赖。启动器会检查关键运行依赖；如果虚拟环境损坏，会自动重新安装锁定依赖。

## 数据与备份

- 主数据库：`memory/casemind.db`
- AITestPilot 数据库：`data/casemindpilot.db`
- 文本记忆、原始文档、向量索引和产物仍保存在 `memory/`、`docs/`、`vector_store/`、`outputs/`。
- 核心 JSON 数据已迁移到 SQLite；原文件被逐项目备份到 `memory/<项目>/_legacy_backup_<UTC时间>/`。

如需检查尚未迁移的旧 JSON，可运行：

```powershell
.\.venv\Scripts\python.exe scripts\migrate_json_to_db.py --dry-run
```

## 项目记忆与历史资料

- 记忆构建完成后统一发布索引、摘要和知识点。失败或取消时可以继续使用上次成功的构建。
- 历史版本恢复的范围是记忆摘要和提示词。向量和知识点随当前文档重新构建。旧项目第一次成功构建时会升级索引中的文档标识。
- 历史 Excel／XMind 可重新上传原文件，用新解析规则识别工作表、画布和步骤编号。扫描 PDF 请先生成可搜索的文本层。
- 项目问答展示可核验的原文摘录。知识点抽取、混合检索和反馈复用按照项目现有运行配置启用。

## Docker

```powershell
docker compose up --build
```

Docker 前端使用 `5174`，后端使用 `8900`，与本地启动端口一致。
