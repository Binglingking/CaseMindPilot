"""CI/CD 集成 API — /api/atp/ci（M8 实现）

提供 CI 触发、状态查询、变更影响分析和配置管理功能。

所有端点需要 Feature Flag `enable_atp_ci_integration` 开启后才注册。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from ._helpers import _uid, _now, _ensure_casemind_project

router = APIRouter()


@router.post("/ci/analyze")
async def ci_analyze_impact(req: Request):
    """分析代码变更对测试用例的影响（不执行测试）。

    请求体：
        {
            "project_id": "项目ID",
            "changed_files": ["src/payment/checkout.js", "src/auth/login.js"],
            "git_commit_sha": "abc12345",      // 可选
            "git_branch": "feature/checkout",  // 可选
            "source": "github|gitlab|manual"    // 可选，变更来源
        }

    返回：
        - 受影响的模块列表
        - 受影响的用例数量和 ID
        - 推荐执行策略（smoke/full/risk-based）
        - 风险分组
        - 变更摘要
    """
    body = await req.json()
    project_id = body.get("project_id", "")
    changed_files = body.get("changed_files", [])
    git_commit_sha = body.get("git_commit_sha", "")
    git_branch = body.get("git_branch", "")
    source = body.get("source", "manual")

    if not project_id:
        raise HTTPException(400, "project_id is required")

    if not changed_files:
        # 尝试从 Git 获取变更
        try:
            from backend.aitestpilot.ci_analyzer import analyze_ci_impact_from_git
            import os

            impact = await analyze_ci_impact_from_git(
                project_id=project_id,
                repo_path=os.getcwd(),
            )
            return {
                "impact": impact.to_dict(),
                "source": "git",
                "available": True,
            }
        except Exception:
            raise HTTPException(400, "changed_files is required when git is unavailable")

    from backend.aitestpilot.ci_analyzer import analyze_ci_impact

    try:
        impact = await analyze_ci_impact(
            project_id=project_id,
            changed_files=changed_files,
            git_commit_sha=git_commit_sha,
            git_branch=git_branch,
        )
        return {
            "impact": impact.to_dict(),
            "source": source,
            "available": True,
        }
    except Exception as e:
        raise HTTPException(500, f"变更影响分析失败：{e}")


@router.post("/ci/trigger")
async def ci_trigger(req: Request):
    """CI 触发测试执行。

    请求体：
        {
            "project_id": "项目ID",
            "changed_files": ["src/payment/checkout.js"],  // 可选，不传则全量
            "mode": "auto",               // smoke | full | auto | risk-based
            "git_commit_sha": "abc12345",  // 可选
            "git_branch": "feature/xxx",   // 可选
            "ci_context": {                // 可选，CI 上下文
                "pr_number": "42",
                "repo": "org/repo",
                "event": "pull_request",
                "actor": "username"
            }
        }

    流程：
        1. 分析变更影响（如果提供了 changed_files）
        2. 确定执行范围和模式
        3. 创建 TestRun 并入队执行
        4. 返回 run_id 供 CI 轮询状态

    返回：
        {
            "run_id": "xxx",
            "mode": "smoke",
            "case_count": 15,
            "status_url": "/api/atp/ci/status/xxx"
        }
    """
    body = await req.json()
    project_id = body.get("project_id", "")
    changed_files = body.get("changed_files", [])
    mode = body.get("mode", "auto")
    git_commit_sha = body.get("git_commit_sha", "")
    git_branch = body.get("git_branch", "")
    ci_context = body.get("ci_context", {})

    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.db_executor import get_runner
    # M1-1：CI 触发前先校验 CaseMind 项目存在（此前完全不校验）
    _ensure_casemind_project(project_id)

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)
        all_cases = await case_repo.list(project_id=project_id)

        target_case_ids: list[str] = []
        resolved_mode = mode

        if changed_files:
            # 分析变更影响
            from backend.aitestpilot.ci_analyzer import analyze_ci_impact

            impact = await analyze_ci_impact(
                project_id=project_id,
                changed_files=changed_files,
                git_commit_sha=git_commit_sha,
                git_branch=git_branch,
            )

            target_case_ids = impact.recommended_case_ids
            if mode == "auto":
                resolved_mode = impact.recommended_mode

            # 存储变更分析结果到 ci_context
            ci_context["_impact"] = impact.to_dict()
        else:
            # 无变更文件 → 全量用例
            target_case_ids = [getattr(c, "id", "") for c in all_cases]

        if not target_case_ids:
            return {
                "run_id": "",
                "mode": resolved_mode,
                "case_count": 0,
                "status": "skipped",
                "message": "无受影响的用例需要执行",
                "available": True,
            }

        # 创建 TestRun
        run_repo = Repository("test_runs", session)
        run = await run_repo.create({
            "id": _uid(),
            "project_id": project_id,
            "name": f"CI: {git_branch or 'manual'} ({git_commit_sha[:8] if git_commit_sha else 'local'})",
            "trigger_type": "CI",
            # 修复清单#14：case_ids 裸列已删，case_ids_json 是唯一存储
            "case_ids_json": json.dumps(target_case_ids),
            "env_json": json.dumps(ci_context.get("_env", {})),
            "status": "QUEUED",
            "execution_mode": resolved_mode,
            "triggered_by": "ci",
            "ci_context_json": json.dumps(ci_context, ensure_ascii=False),
            "progress_json": json.dumps({
                "current": 0,
                "total": len(target_case_ids),
                "percent": 0,
                "message": "CI 触发，等待执行...",
            }),
            "created_at": _now(),
        })

    # 入队执行
    runner = get_runner()
    runner.enqueue(run.id)

    return {
        "run_id": run.id,
        "mode": resolved_mode,
        "case_count": len(target_case_ids),
        "status": "queued",
        "status_url": f"/api/atp/ci/status/{run.id}",
        "available": True,
    }


@router.get("/ci/status/{run_id}")
async def ci_status(run_id: str, req: Request = None):
    """CI 查询执行状态（用于轮询）。

    返回当前 run 的状态、进度、摘要和 Bug 数量。
    CI 系统轮询此端点直到 status 为 PASSED/FAILED/CANCELED。

    返回格式（适合 CI 消费）：
        {
            "run_id": "xxx",
            "status": "RUNNING|PASSED|FAILED|CANCELED",
            "progress": {"current": 5, "total": 15, "percent": 33},
            "summary": {"passed": 3, "failed": 1, "pass_rate": 75},
            "ready": false,          // 是否已完成
            "bugs_found": 1,
            "coverage": {...},
            "conclusion": "success|failure|cancelled"
        }
    """
    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository

    async with async_session_factory() as session:
        run_repo = Repository("test_runs", session)

        run = await run_repo.get(run_id)
        if not run:
            raise HTTPException(404, "Run not found")

        status = getattr(run, "status", "UNKNOWN")
        progress = json.loads(getattr(run, "progress_json", "{}") or "{}")
        summary = json.loads(getattr(run, "summary_json", "{}") or "{}")

        # 检查 Bug 数量
        bug_repo = Repository("bugs", session)
        bugs = await bug_repo.list(project_id=getattr(run, "project_id", ""))
        run_bugs = [
            b for b in bugs
            if getattr(run, "id", "") == json.loads(
                getattr(b, "evidence_json", "{}") or "{}"
            ).get("run_id", "")
        ]

        ready = status in ("PASSED", "FAILED", "CANCELED", "BLOCKED")
        conclusion = (
            "success" if status == "PASSED"
            else "failure" if status in ("FAILED", "BLOCKED")
            else "cancelled" if status == "CANCELED"
            else "pending"
        )

        return {
            "run_id": run_id,
            "status": status,
            "progress": progress,
            "summary": summary,
            "ready": ready,
            "bugs_found": len(run_bugs),
            "conclusion": conclusion,
            "available": True,
        }


@router.get("/ci/config")
async def get_ci_config(
    project_id: str = Query(..., description="项目 ID"),
    req: Request = None,
):
    """获取项目的 CI 集成配置。

    返回推荐的 CI 配置示例（GitHub Actions / GitLab CI 的 YAML 片段）。
    """
    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)
        cases = await case_repo.list(project_id=project_id)
        case_count = len(cases)

        # 获取风险分布
        high_risk = sum(1 for c in cases if (getattr(c, "risk_score", 0) or 0) >= 80)
        medium_risk = sum(1 for c in cases if 50 <= (getattr(c, "risk_score", 0) or 0) < 80)

        # M1-1：展示名取项目环境配置；未配置时回落项目名本身（不再误查 uuid 空表）
        project_repo = Repository("projects", session)
        project = await project_repo.find_by(project_name=project_id)
        project_name = getattr(project, "name", project_id) if project else project_id

    return {
        "project_id": project_id,
        "project_name": project_name,
        "case_count": case_count,
        "risk_distribution": {
            "high": high_risk,
            "medium": medium_risk,
            "low": case_count - high_risk - medium_risk,
        },
        "github_action_example": _github_action_example(project_id),
        "gitlab_ci_example": _gitlab_ci_example(project_id),
        "available": True,
    }


@router.post("/ci/webhook")
async def ci_webhook(req: Request):
    """接收 GitHub/GitLab Webhook 事件。

    自动解析 push/pull_request 事件，提取变更文件列表，
    触发分析和执行。

    支持：
    - GitHub Push Event
    - GitHub Pull Request Event
    - GitLab Push Event
    - GitLab Merge Request Event

    需要在 Webhook 配置中设置 Secret 验证。
    """
    body = await req.json()
    event_type = req.headers.get("X-GitHub-Event", "") or req.headers.get("X-Gitlab-Event", "")

    if not event_type:
        raise HTTPException(400, "Missing webhook event header (X-GitHub-Event or X-Gitlab-Event)")

    # 解析事件
    project_id = ""
    changed_files: list[str] = []
    git_commit_sha = ""
    git_branch = ""
    pr_number = ""
    repo_name = ""

    if event_type == "push":
        # GitHub Push Event
        repo_name = body.get("repository", {}).get("full_name", "")
        git_commit_sha = body.get("after", "")[:8]
        git_branch = (body.get("ref", "") or "").replace("refs/heads/", "")
        # 从 commits 提取变更文件
        for commit in body.get("commits", []):
            changed_files.extend(commit.get("added", []))
            changed_files.extend(commit.get("modified", []))
            changed_files.extend(commit.get("removed", []))
        project_id = body.get("repository", {}).get("name", "")

    elif event_type == "pull_request":
        # GitHub Pull Request Event
        repo_name = body.get("repository", {}).get("full_name", "")
        pr_data = body.get("pull_request", {})
        git_commit_sha = pr_data.get("head", {}).get("sha", "")[:8]
        git_branch = pr_data.get("head", {}).get("ref", "")
        pr_number = str(pr_data.get("number", ""))
        project_id = body.get("repository", {}).get("name", "")

        # 从 PR 获取变更文件（需要调用 GitHub API，这里做简化处理）
        # 实际应调用 GET /repos/{owner}/{repo}/pulls/{pr_number}/files

    elif event_type == "Push Hook" or event_type == "Merge Request Hook":
        # GitLab Events
        repo_name = body.get("project", {}).get("path_with_namespace", "")
        git_commit_sha = body.get("checkout_sha", body.get("after", ""))[:8]
        git_branch = (body.get("ref", "") or "").replace("refs/heads/", "")
        for commit in body.get("commits", []):
            changed_files.extend(commit.get("added", []))
            changed_files.extend(commit.get("modified", []))
            changed_files.extend(commit.get("removed", []))
        project_id = body.get("project", {}).get("name", "")

    else:
        raise HTTPException(400, f"Unsupported event type: {event_type}")

    # 如果无法从 Webhook 解析出 project_id，需要从 DB 查找映射
    if not project_id:
        raise HTTPException(400, "Cannot determine project_id from webhook payload")

    # 去重
    changed_files = list(set(changed_files))

    if not changed_files:
        return {
            "event": event_type,
            "message": "No file changes detected, skipping analysis",
            "available": True,
        }

    # 触发 CI 分析 + 执行
    from backend.aitestpilot.ci_analyzer import analyze_ci_impact

    impact = await analyze_ci_impact(
        project_id=project_id,
        changed_files=changed_files,
        git_commit_sha=git_commit_sha,
        git_branch=git_branch,
    )

    # 创建执行
    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.db_executor import get_runner

    async with async_session_factory() as session:
        run_repo = Repository("test_runs", session)
        target_ids = impact.recommended_case_ids

        ci_context = {
            "pr_number": pr_number,
            "repo": repo_name,
            "event": event_type,
            "git_commit_sha": git_commit_sha,
            "git_branch": git_branch,
            "_impact": impact.to_dict(),
        }

        run = await run_repo.create({
            "id": _uid(),
            "project_id": project_id,
            "name": f"CI Webhook: {event_type} on {git_branch}",
            "trigger_type": "CI",
            # 修复清单#14：case_ids 裸列已删，case_ids_json 是唯一存储
            "case_ids_json": json.dumps(target_ids),
            "env_json": "{}",
            "status": "QUEUED",
            "execution_mode": impact.recommended_mode,
            "triggered_by": "ci",
            "ci_context_json": json.dumps(ci_context, ensure_ascii=False),
            "progress_json": json.dumps({
                "current": 0, "total": len(target_ids), "percent": 0,
                "message": f"Webhook {event_type} 触发执行",
            }),
            "created_at": _now(),
        })

    get_runner().enqueue(run.id)

    return {
        "event": event_type,
        "run_id": run.id,
        "impact": impact.to_dict(),
        "status_url": f"/api/atp/ci/status/{run.id}",
        "available": True,
    }


# ---- 配置示例生成 ----

def _github_action_example(project_id: str) -> str:
    """生成 GitHub Actions 配置示例。"""
    return f"""name: AITestPilot Smart Test
on:
  pull_request:
    branches: [main, develop]
  push:
    branches: [main]

jobs:
  smart-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Get changed files
        id: changed-files
        uses: tj-actions/changed-files@v41

      - name: Trigger AITestPilot
        uses: casemindpilot/github-action@v1
        with:
          api_url: ${{{{ secrets.AITESTPILOT_API_URL }}}}
          api_key: ${{{{ secrets.AITESTPILOT_API_KEY }}}}
          project_id: "{project_id}"
          mode: auto
          min_coverage: 80
          fail_on_bug: true
          changed_files: ${{{{ steps.changed-files.outputs.all_changed_files }}}}
"""


def _gitlab_ci_example(project_id: str) -> str:
    """生成 GitLab CI 配置示例。"""
    return f"""aitestpilot-smart-test:
  stage: test
  image: curlimages/curl:latest
  script:
    - |
      CHANGED_FILES=$(git diff --name-only origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME...$CI_COMMIT_SHA | tr '\\n' ',')

      curl -X POST $AITESTPILOT_API_URL/api/atp/ci/trigger \\
        -H "Content-Type: application/json" \\
        -d '{{
          "project_id": "{project_id}",
          "changed_files": "'$CHANGED_FILES'",
          "mode": "auto",
          "git_commit_sha": "'$CI_COMMIT_SHORT_SHA'",
          "git_branch": "'$CI_COMMIT_REF_NAME'",
          "ci_context": {{
            "mr_number": "'$CI_MERGE_REQUEST_IID'",
            "repo": "'$CI_PROJECT_PATH'",
            "event": "merge_request"
          }}
        }}'

      # Poll for results
      # ... (see full GitLab CI template in docs)
  only:
    - merge_requests
    - main
"""
