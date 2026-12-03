"""
One-shot migration: CaseMind memory/*.json + AITestPilot data/store.json -> SQLite.

Usage:
    python scripts/migrate_to_sqlite.py [--src-casemind D:/CaseMind] [--src-atp D:/Users/Admin/...]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from backend.db.engine import engine
from backend.db.models import (
    Project, Requirement, FeaturePoint, KnowledgePoint,
    TestCase, CaseStep, AutomationScript, TestRun, TestResult,
    Bug, Report, VisualBaseline, ChatMessage, Settings
)


async_session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _uid() -> str:
    return str(uuid4())


def _now() -> str:
    from datetime import datetime
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


async def migrate_casemind_project(session: AsyncSession, project_path: Path):
    """Migrate one CaseMind project folder (memory/<project_name>/)."""
    project_name = project_path.name
    if project_name == "_global":
        return

    # project.json
    proj_file = project_path / "project.json"
    if not proj_file.exists():
        print(f"  SKIP {project_name}: no project.json")
        return
    with open(proj_file, "r", encoding="utf-8") as f:
        pdata = json.load(f)

    pid = _uid()
    project = Project(
        id=pid,
        name=project_name,
        description="",
        password_hash=pdata.get("password_hash", ""),
        created_at=pdata.get("created_at", _now()),
    )
    session.add(project)
    print(f"  Project: {project_name}")

    # knowledge_points.json
    kp_file = project_path / "knowledge_points.json"
    if kp_file.exists():
        with open(kp_file, "r", encoding="utf-8") as f:
            kps = json.load(f)
        if isinstance(kps, list):
            for kp in kps:
                session.add(KnowledgePoint(
                    id=_uid(),
                    project_id=pid,
                    kp_id=kp.get("kp_id", ""),
                    content=kp.get("content", ""),
                    category=kp.get("type", ""),
                    source_file=kp.get("source", {}).get("file", "") if isinstance(kp.get("source"), dict) else "",
                    embedding_ref=kp.get("kp_id", ""),
                    created_at=kp.get("extracted_at", _now()),
                ))
        print(f"    knowledge_points: {len(kps)}")

    # feature_points (from features.json or knowledge_points.seq.json)
    fp_file = project_path / "knowledge_points.seq.json"
    if fp_file.exists():
        with open(fp_file, "r", encoding="utf-8") as f:
            fps = json.load(f)
        if isinstance(fps, list):
            for fp in fps:
                session.add(FeaturePoint(
                    id=_uid(),
                    project_id=pid,
                    fp_id=fp.get("fp_id", fp.get("kp_id", "")),
                    name=fp.get("name", fp.get("kp_id", "")),
                    description=fp.get("content", fp.get("description", "")),
                    priority="P1",
                    created_at=fp.get("created_at", _now()),
                ))
        print(f"    feature_points: {len(fps)}")

    # feedback
    feedback_file = project_path / "feedback.json"
    if feedback_file.exists():
        with open(feedback_file, "r", encoding="utf-8") as f:
            feedback_data = json.load(f)
        # Store as settings row
        

    await session.commit()
    print(f"  DONE {project_name}")


async def migrate_aitestpilot_store(session: AsyncSession, store_path: Path):
    """Migrate AITestPilot data/store.json."""
    if not store_path.exists():
        print("  No AITestPilot store.json found")
        return

    with open(store_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Settings
    settings_data = data.get("settings", {})
    if settings_data:
        session.add(Settings(key="aitestpilot_llm", value_json=json.dumps(settings_data, ensure_ascii=False)))

    # Projects: merge into existing if same name, else create new
    existing_projects = {}
    for proj_data in data.get("projects", []):
        name = proj_data.get("name", "")
        # Check if project with same name already exists
        from sqlalchemy import select
        result = await session.execute(select(Project).where(Project.name == name))
        existing = result.scalar_one_or_none()
        if existing:
            pid = existing.id
            existing_projects[proj_data["id"]] = pid
        else:
            pid = proj_data.get("id", _uid())
            existing_projects[proj_data["id"]] = pid
            session.add(Project(
                id=pid,
                name=name,
                description=proj_data.get("description", ""),
                created_at=proj_data.get("created_at", _now()),
            ))
        print(f"  ATP Project: {name} -> {pid}")

    await session.flush()

    # Requirements
    for req_data in data.get("requirements", []):
        pid = existing_projects.get(req_data.get("project_id", ""), req_data.get("project_id", ""))
        session.add(Requirement(
            id=req_data.get("id", _uid()),
            project_id=pid,
            title=req_data.get("title", ""),
            raw_content=req_data.get("raw_content", ""),
            parsed_features_json=json.dumps(req_data.get("parsed_features", []), ensure_ascii=False),
            parsed_test_points_json=json.dumps(req_data.get("parsed_test_points", []), ensure_ascii=False),
            ambiguities_json=json.dumps(req_data.get("ambiguities", []), ensure_ascii=False),
            version=req_data.get("version", 1),
            status=req_data.get("status", "DRAFT"),
            created_at=req_data.get("created_at", _now()),
            updated_at=req_data.get("updated_at", _now()),
        ))
    print(f"    requirements: {len(data.get('requirements', []))}")

    # TestCases (ATP)
    atp_case_to_id = {}
    for tc_data in data.get("test_cases", []):
        cid = tc_data.get("id", _uid())
        atp_case_to_id[cid] = cid
        pid = existing_projects.get(tc_data.get("project_id", ""), tc_data.get("project_id", ""))
        session.add(TestCase(
            id=cid,
            project_id=pid,
            requirement_id=tc_data.get("requirement_id", ""),
            case_id=tc_data.get("id", _uid()),
            title=tc_data.get("title", ""),
            priority=tc_data.get("priority", "P1"),
            case_type=tc_data.get("case_type", "FUNCTIONAL"),
            execution_engine=tc_data.get("execution_engine", "DOM"),
            preconditions=tc_data.get("preconditions", ""),
            tags_json=json.dumps(tc_data.get("tags", []), ensure_ascii=False),
            test_data_json=json.dumps(tc_data.get("test_data", {}), ensure_ascii=False),
            review_status=tc_data.get("review_status", "PENDING"),
            automation_status=tc_data.get("automation_status", "DRAFT"),
            source=tc_data.get("source", "AI_GENERATED"),
            hit_count=tc_data.get("hit_count", 0),
            created_at=tc_data.get("created_at", _now()),
            updated_at=tc_data.get("updated_at", _now()),
        ))
    print(f"    test_cases: {len(data.get('test_cases', []))}")

    await session.flush()

    # Steps
    step_count = 0
    for tc_data in data.get("test_cases", []):
        cid = atp_case_to_id.get(tc_data.get("id"), tc_data.get("id"))
        for step in tc_data.get("steps", []):
            session.add(CaseStep(
                id=_uid(),
                case_id=cid,
                step_no=step.get("step", step_count + 1),
                action=step.get("action", ""),
                expected=step.get("expected", ""),
                data=step.get("data", ""),
            ))
            step_count += 1
    print(f"    case_steps: {step_count}")

    # Scripts
    for scr_data in data.get("automation_scripts", []):
        session.add(AutomationScript(
            id=scr_data.get("id", _uid()),
            case_id=scr_data.get("case_id", ""),
            engine=scr_data.get("engine", "DOM"),
            code=scr_data.get("code", ""),
            selectors_json=json.dumps(scr_data.get("selectors", {}), ensure_ascii=False),
            status=scr_data.get("status", "GENERATED"),
            created_at=scr_data.get("created_at", _now()),
        ))
    print(f"    automation_scripts: {len(data.get('automation_scripts', []))}")

    # Runs + Results
    for run_data in data.get("test_runs", []):
        pid = existing_projects.get(run_data.get("project_id", ""), run_data.get("project_id", ""))
        session.add(TestRun(
            id=run_data.get("id", _uid()),
            project_id=pid,
            name=run_data.get("name", ""),
            case_ids_json=json.dumps(run_data.get("case_ids", []), ensure_ascii=False),
            env_json=json.dumps(run_data.get("env", {}), ensure_ascii=False),
            status=run_data.get("status", "QUEUED"),
            summary_json=json.dumps(run_data.get("summary", {}), ensure_ascii=False),
            progress_json=json.dumps(run_data.get("progress", {}), ensure_ascii=False),
            created_at=run_data.get("created_at", _now()),
            started_at=run_data.get("started_at"),
            finished_at=run_data.get("finished_at"),
        ))
    print(f"    test_runs: {len(data.get('test_runs', []))}")

    for res_data in data.get("test_results", []):
        session.add(TestResult(
            id=res_data.get("id", _uid()),
            run_id=res_data.get("run_id", ""),
            case_id=res_data.get("case_id", ""),
            status=res_data.get("status", "FAILED"),
            duration_ms=res_data.get("duration_ms", 0),
            step_results_json=json.dumps(res_data.get("step_results", []), ensure_ascii=False),
            screenshots_json=json.dumps(res_data.get("screenshots", []), ensure_ascii=False),
            ai_diagnosis_json=json.dumps(res_data.get("ai_diagnosis", {}), ensure_ascii=False),
            created_at=res_data.get("created_at", _now()),
        ))
    print(f"    test_results: {len(data.get('test_results', []))}")

    # Bugs
    for bug_data in data.get("bugs", []):
        pid = existing_projects.get(bug_data.get("project_id", ""), bug_data.get("project_id", ""))
        session.add(Bug(
            id=bug_data.get("id", _uid()),
            project_id=pid,
            title=bug_data.get("title", ""),
            description=bug_data.get("description", ""),
            severity=bug_data.get("severity", "MAJOR"),
            bug_type=bug_data.get("bug_type", "FUNCTIONAL"),
            related_case_ids_json=json.dumps(bug_data.get("related_case_ids", []), ensure_ascii=False),
            status=bug_data.get("status", "OPEN"),
            ai_confidence=int(float(bug_data.get("ai_confidence", 0.75)) * 100),
            created_at=bug_data.get("created_at", _now()),
        ))
    print(f"    bugs: {len(data.get('bugs', []))}")

    await session.commit()
    print("  ATP migration complete")


async def main():
    parser = argparse.ArgumentParser(description="Migrate legacy data to SQLite")
    parser.add_argument("--src-casemind", default="D:/CaseMind")
    parser.add_argument("--src-atp", default="D:/Users/Admin/Documents/AITestPilot")
    args = parser.parse_args()

    from backend.db.models import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session_factory() as session:
        # Migrate CaseMind projects
        casemind_memory = Path(args.src_casemind) / "memory"
        if casemind_memory.exists():
            print("=== Migrating CaseMind projects ===")
            for child in sorted(casemind_memory.iterdir()):
                if child.is_dir():
                    await migrate_casemind_project(session, child)

        # Migrate AITestPilot store
        atp_store = Path(args.src_atp) / "data" / "store.json"
        print("=== Migrating AITestPilot data ===")
        await migrate_aitestpilot_store(session, atp_store)

    print("=== Migration complete ===")


if __name__ == "__main__":
    asyncio.run(main())
