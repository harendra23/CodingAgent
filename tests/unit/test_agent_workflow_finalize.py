import json
import subprocess
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from ai_dev_agent.application.dtos.agent_workflow import (
    CodeGenerationDraft,
    GeneratedFile,
    WorkflowStageType,
)
from ai_dev_agent.application.services.agent_workflow_chunks_run import (
    AgentWorkflowService,
)
from ai_dev_agent.application.services.agent_workflow_service_operations import (
    WorkflowExecutionError,
    WorkflowOperations,
    WorkflowState,
)


class FakeGitService:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def commit_and_push(self, **kwargs) -> tuple[str, str]:
        self.calls.append(kwargs)
        return "agent/proj-7-update", "abc123"


class FakeGitHubService:
    def __init__(self, fail_first_pr_creation: bool = False) -> None:
        self.created_prs: list[dict[str, str]] = []
        self.fail_first_pr_creation = fail_first_pr_creation

    def build_pr_body(self, content) -> str:
        return f"## {content.summary}"

    def create_draft_pr(self, **kwargs) -> str:
        self.created_prs.append(kwargs)
        if self.fail_first_pr_creation:
            self.fail_first_pr_creation = False
            raise RuntimeError("Temporary GitHub failure")
        return "https://github.com/acme/example/pull/42"


def build_operations() -> WorkflowOperations:
    operations = object.__new__(WorkflowOperations)
    operations.git_service = FakeGitService()
    operations.github_service = FakeGitHubService()
    return operations


def add_stage(state: WorkflowState, stage_id: str, stage_name: str) -> dict:
    artifact = {
        "summary": f"{stage_name} summary",
        "sections": (
            [{"heading": "Proposed Unit Test Cases", "items": ["case 1"]}]
            if stage_id == "unit_tests"
            else []
        ),
    }
    stage = {
        "id": stage_id,
        "name": stage_name,
        "status": "completed",
        "approval_status": "pending",
        "artifact": artifact,
    }
    state["stages"].append(stage)
    state.setdefault("artifacts", {})[stage_id] = json.dumps(
        {"artifact": artifact}
    )
    return {"stages": state["stages"], "artifacts": state["artifacts"]}


@pytest.mark.asyncio
async def test_finalize_requires_approval_before_pr_generation_and_git_operations(
    monkeypatch,
) -> None:
    operations = build_operations()
    state: WorkflowState = {
        "jira_issue_key": "PROJ-7",
        "repository_url": "https://github.com/acme/example",
        "repository_path": "C:/repos/example",
        "changed_files": ["src/app.py"],
        "stages": [],
        "artifacts": {},
    }

    async def generate_stage(state, stage_id, stage_name):
        return add_stage(state, stage_id, stage_name)

    monkeypatch.setattr(operations, "generate_stage", generate_stage)

    await operations.run_finalize_chunk(state)
    assert state["current_stage"] == WorkflowStageType.UNIT_TESTS
    assert state["status"] == "awaiting_approval"
    assert [stage["id"] for stage in state["stages"]] == [
        "unit_tests",
        "traceability_matrix",
    ]
    assert operations.git_service.calls == []

    await operations.run_pull_request_chunk(state)
    assert state["current_stage"] == WorkflowStageType.PULL_REQUEST
    assert state["status"] == "awaiting_approval"
    assert state["pending_pr_body"] == "## Pull Request summary"
    assert operations.git_service.calls == []
    assert operations.github_service.created_prs == []

    await operations.run_git_operations(state)
    assert state["status"] == "completed"
    assert state["current_stage"] == WorkflowStageType.COMPLETED
    assert state["branch_name"] == "agent/proj-7-update"
    assert state["commit_sha"] == "abc123"
    assert state["pr_url"] == "https://github.com/acme/example/pull/42"
    assert json.loads(state["artifacts"]["git_operations"])["pr_url"] == state["pr_url"]
    assert state["stages"][-1]["id"] == "git_operations"
    assert operations.git_service.calls[0]["files"] == ["src/app.py"]
    assert operations.github_service.created_prs[0]["body"] == "## Pull Request summary"


@pytest.mark.asyncio
async def test_approval_persists_each_final_stage_and_resumes_delivery(
    monkeypatch,
) -> None:
    run_id = UUID("b7ed2117-4e42-4bc2-9644-643af21d69a8")
    operations = build_operations()
    state: WorkflowState = {
        "run_id": str(run_id),
        "current_stage": WorkflowStageType.UNIT_TESTS,
        "status": "awaiting_approval",
        "jira_issue_key": "PROJ-7",
        "repository_url": "https://github.com/acme/example",
        "repository_path": "C:/repos/example",
        "changed_files": ["src/app.py"],
        "stages": [],
        "artifacts": {},
    }
    add_stage(state, "unit_tests", "Unit Tests")
    add_stage(state, "traceability_matrix", "Traceability Matrix")

    async def generate_stage(current_state, stage_id, stage_name):
        return add_stage(current_state, stage_id, stage_name)

    monkeypatch.setattr(operations, "generate_stage", generate_stage)

    class Repository:
        def __init__(self) -> None:
            self.saved_states: list[dict] = []

        async def get(self, requested_id):
            return SimpleNamespace(workflow_state=deepcopy(state))

        async def update(
            self,
            requested_id,
            *,
            current_stage,
            status,
            workflow_state,
        ) -> None:
            state.clear()
            state.update(deepcopy(workflow_state))
            self.saved_states.append(deepcopy(workflow_state))

    repository = Repository()
    service = object.__new__(AgentWorkflowService)
    service._workflow_run_repository = repository
    service.ops = operations
    operations.github_service.fail_first_pr_creation = True

    pr_draft = await service.approve(run_id)
    assert pr_draft["current_stage"] == WorkflowStageType.PULL_REQUEST
    assert pr_draft["status"] == "awaiting_approval"
    assert repository.saved_states[-1]["current_stage"] == WorkflowStageType.PULL_REQUEST
    assert operations.git_service.calls == []

    with pytest.raises(RuntimeError, match="Temporary GitHub failure"):
        await service.approve(run_id)
    assert state["current_stage"] == WorkflowStageType.GIT_OPERATIONS
    assert state["status"] == "running"

    completed = await service.approve(run_id)
    assert completed["status"] == "completed"
    assert completed["current_stage"] == WorkflowStageType.COMPLETED
    assert repository.saved_states[-1]["status"] == "completed"
    assert repository.saved_states[-1]["pr_url"] == completed["pr_url"]
    assert len(operations.git_service.calls) == 2
    assert len(operations.github_service.created_prs) == 2


@pytest.mark.asyncio
async def test_regenerating_unit_tests_clears_downstream_state_and_waits_for_approval() -> None:
    run_id = UUID("b7ed2117-4e42-4bc2-9644-643af21d69a8")
    state: WorkflowState = {
        "run_id": str(run_id),
        "current_stage": WorkflowStageType.UNIT_TESTS,
        "status": "rejected",
        "stages": [
            {"id": stage_id}
            for stage_id in ("unit_tests", "traceability_matrix", "pull_request")
        ],
        "artifacts": {
            stage_id: "{}"
            for stage_id in ("unit_tests", "traceability_matrix", "pull_request")
        },
        "test_execution": {"status": "stale"},
        "pending_pr_body": "stale body",
        "branch_name": "stale-branch",
        "commit_sha": "stale-commit",
        "pr_url": "stale-url",
    }

    class Repository:
        async def get(self, requested_id):
            return SimpleNamespace(workflow_state=state)

        async def update(self, **kwargs):
            assert kwargs["status"] == "awaiting_approval"

    class Operations:
        async def run_finalize_chunk(self, current_state):
            assert current_state["stages"] == []
            assert current_state["artifacts"] == {}
            assert "pending_pr_body" not in current_state
            assert "test_execution" not in current_state
            current_state["status"] = "awaiting_approval"
            current_state["stages"].append({"id": "unit_tests"})
            return current_state

    service = object.__new__(AgentWorkflowService)
    service._workflow_run_repository = Repository()
    service.ops = Operations()

    result = await service.regenerate(run_id)

    assert result["current_stage"] == WorkflowStageType.UNIT_TESTS
    assert result["status"] == "awaiting_approval"
    assert [stage["id"] for stage in result["stages"]] == ["unit_tests"]


@pytest.mark.asyncio
async def test_code_generation_applies_executable_test_files_as_part_of_the_patch(
    monkeypatch,
    tmp_path,
) -> None:
    operations = object.__new__(WorkflowOperations)
    operations.skill = "Workflow instructions"
    draft = CodeGenerationDraft(
        summary="Add a calculator and its tests.",
        files=[
            GeneratedFile(path="src/calculator.py", content="def add(a, b):\n    return a + b\n"),
            GeneratedFile(
                path="tests/test_calculator.py",
                content=(
                    "from src.calculator import add\n\n"
                    "def test_add():\n"
                    "    assert add(2, 3) == 5\n"
                ),
            ),
        ],
    )
    prompts: list[str] = []

    async def invoke(messages, output_model):
        prompts.append(messages[0].content)
        return draft

    monkeypatch.setattr(operations, "_invoke_llm_with_retry", invoke)
    subprocess.run(
        ["git", "init", "--quiet", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    original_write_text = Path.write_text

    def write_text(path, data, *args, **kwargs):
        if path == Path("C:/CodingAgent/last_generated.patch"):
            return len(data)
        return original_write_text(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write_text)
    state: WorkflowState = {
        "jira_issue_key": "PROJ-7",
        "confluence_page_id": "701",
        "jira_content": "Add calculation",
        "confluence_content": "The addition function returns a sum",
        "assessment": {},
        "repository_url": "https://github.com/acme/example",
        "repository_path": str(tmp_path),
        "repository_context": "### src/calculator.py\n",
        "changed_files": [],
        "stages": [],
        "artifacts": {},
    }

    result = await operations.generate_stage(state, "code_generation", "Code Generation")

    assert state["changed_files"] == [
        "src/calculator.py",
        "tests/test_calculator.py",
    ]
    assert (tmp_path / "tests" / "test_calculator.py").exists()
    generated_diff = result["stages"][0]["code_diff"]
    assert "tests/test_calculator.py" in generated_diff
    assert "def test_add()" in generated_diff
    assert "pytest" in prompts[0].lower()
    assert "include them in the returned files list" in prompts[0]


@pytest.mark.asyncio
async def test_code_generation_rejects_patch_without_executable_unit_tests(
    monkeypatch,
    tmp_path,
) -> None:
    operations = object.__new__(WorkflowOperations)
    operations.skill = "Workflow instructions"

    async def invoke(messages, output_model):
        return CodeGenerationDraft(
            summary="Add a calculator.",
            files=[
                GeneratedFile(
                    path="src/calculator.py",
                    content="def add(a, b): return a + b\n",
                )
            ],
        )

    monkeypatch.setattr(operations, "_invoke_llm_with_retry", invoke)
    state: WorkflowState = {
        "jira_issue_key": "PROJ-7",
        "confluence_page_id": "701",
        "jira_content": "Add calculation",
        "confluence_content": "The addition function returns a sum",
        "assessment": {},
        "repository_url": "https://github.com/acme/example",
        "repository_path": str(tmp_path),
        "repository_context": "### src/calculator.py\n",
        "changed_files": [],
        "stages": [],
        "artifacts": {},
    }

    with pytest.raises(
        WorkflowExecutionError,
        match="must include at least one Python pytest file",
    ):
        await operations.generate_stage(state, "code_generation", "Code Generation")


@pytest.mark.asyncio
async def test_unit_test_stage_executes_only_changed_generated_pytest_files(
    tmp_path,
) -> None:
    operations = object.__new__(WorkflowOperations)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_generated.py").write_text(
        "def test_generated_case():\n    assert 2 + 3 == 5\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_unrelated.py").write_text(
        "def test_unrelated_case():\n    assert False\n",
        encoding="utf-8",
    )
    state: WorkflowState = {
        "repository_path": str(tmp_path),
        "changed_files": ["src/app.py", "tests/test_generated.py"],
        "stages": [
            {
                "id": "unit_tests",
                "artifact": {"summary": "Reviewed generated tests.", "sections": []},
            }
        ],
        "artifacts": {},
    }

    execution = await operations.run_generated_unit_tests(state)

    assert execution["status"] == "passed"
    assert execution["return_code"] == 0
    assert "tests/test_generated.py" in execution["command"]
    assert "test_unrelated.py" not in execution["command"]
    assert "1 passed" in execution["stdout"]
    assert not (tmp_path / ".pytest_cache").exists()
    assert state["stages"][0]["artifact"]["sections"][-1]["heading"] == "Test execution"
    assert json.loads(state["artifacts"]["unit_tests"])["test_execution"]["status"] == "passed"


@pytest.mark.asyncio
async def test_unit_test_stage_records_generated_test_failures(tmp_path) -> None:
    operations = object.__new__(WorkflowOperations)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_generated.py").write_text(
        "def test_generated_case():\n    assert 2 + 3 == 6\n",
        encoding="utf-8",
    )
    state: WorkflowState = {
        "repository_path": str(tmp_path),
        "changed_files": ["tests/test_generated.py"],
        "stages": [
            {
                "id": "unit_tests",
                "artifact": {"summary": "Reviewed generated tests.", "sections": []},
            }
        ],
        "artifacts": {},
    }

    execution = await operations.run_generated_unit_tests(state)

    assert execution["status"] == "failed"
    assert execution["return_code"] != 0
    assert "assert (2 + 3) == 6" in execution["stdout"]
    assert "Generated Python tests failed." in state["stages"][0]["artifact"]["summary"]


@pytest.mark.asyncio
async def test_finalize_continues_after_generated_unit_tests_fail(
    monkeypatch,
    tmp_path,
) -> None:
    operations = build_operations()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_generated.py").write_text(
        "def test_generated_case():\n    assert 2 + 3 == 6\n",
        encoding="utf-8",
    )
    state: WorkflowState = {
        "repository_path": str(tmp_path),
        "changed_files": ["tests/test_generated.py"],
        "stages": [],
        "artifacts": {},
    }

    async def generate_stage(current_state, stage_id, stage_name):
        return add_stage(current_state, stage_id, stage_name)

    monkeypatch.setattr(operations, "generate_stage", generate_stage)

    result = await operations.run_finalize_chunk(state)

    assert result["test_execution"]["status"] == "failed"
    assert [stage["id"] for stage in result["stages"]] == [
        "unit_tests",
        "traceability_matrix",
    ]
    assert result["status"] == "awaiting_approval"


@pytest.mark.asyncio
async def test_git_push_failure_is_reported_without_marking_workflow_complete() -> None:
    operations = build_operations()
    state: WorkflowState = {
        "jira_issue_key": "PROJ-7",
        "repository_path": "C:/repos/example",
        "pending_pr_body": "Pull request summary",
        "changed_files": ["src/app.py"],
    }

    def fail_push(**kwargs):
        raise subprocess.CalledProcessError(
            1,
            ["git", "push", "-u", "origin", "feature/proj-7"],
            stderr="remote: Permission to push denied.",
        )

    operations.git_service.commit_and_push = fail_push

    with pytest.raises(
        WorkflowExecutionError,
        match="Git push failed with exit code 1: remote: Permission to push denied.",
    ):
        await operations.run_git_operations(state)

    assert "status" not in state or state["status"] != "completed"
    assert operations.github_service.created_prs == []


@pytest.mark.asyncio
async def test_unit_test_stage_continues_when_subprocesses_are_unavailable(
    monkeypatch,
    tmp_path,
) -> None:
    operations = object.__new__(WorkflowOperations)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_generated.py").write_text(
        "def test_generated_case():\n    assert True\n",
        encoding="utf-8",
    )
    state: WorkflowState = {
        "repository_path": str(tmp_path),
        "changed_files": ["tests/test_generated.py"],
        "stages": [
            {
                "id": "unit_tests",
                "artifact": {"summary": "Reviewed generated tests.", "sections": []},
            }
        ],
        "artifacts": {},
    }

    def unsupported_subprocess(*args, **kwargs):
        raise NotImplementedError("Subprocesses are unavailable.")

    monkeypatch.setattr(subprocess, "run", unsupported_subprocess)

    execution = await operations.run_generated_unit_tests(state)

    assert execution["status"] == "unavailable"
    assert execution["return_code"] is None
    assert "Subprocesses are unavailable." in execution["stderr"]
    assert state["stages"][0]["artifact"]["sections"][-1]["heading"] == "Test execution"


@pytest.mark.asyncio
async def test_unit_test_stage_reports_when_no_generated_test_file_exists(tmp_path) -> None:
    operations = object.__new__(WorkflowOperations)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("value = 1\n", encoding="utf-8")
    state: WorkflowState = {
        "repository_path": str(tmp_path),
        "changed_files": ["src/app.py"],
        "stages": [
            {
                "id": "unit_tests",
                "artifact": {"summary": "Reviewed generated tests.", "sections": []},
            }
        ],
        "artifacts": {},
    }

    execution = await operations.run_generated_unit_tests(state)

    assert execution["status"] == "not_run"
    assert "No generated Python test files" in execution["stderr"]
