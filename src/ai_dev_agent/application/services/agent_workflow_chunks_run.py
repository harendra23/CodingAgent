from typing import Any
from unittest import result
from uuid import UUID, uuid4
from zipfile import Path

from typing import cast
from uuid_utils import uuid4
from langchain_core.language_models import BaseChatModel

from ai_dev_agent.application.dtos.agent_workflow import WorkflowStageType, GeneratedFile, CodeGenerationDraft
from ai_dev_agent.application.dtos.requirements_validation import StoredRequirementValidation
## from ai_dev_agent.application.services.agent_workflow_service import WorkflowState
from ai_dev_agent.application.services.agent_workflow_service_operations import PatchRepairRequiredError, WorkflowExecutionError, WorkflowState, build_agent_workflow_graph, WorkflowOperations, GeneratedFile, CodeGenerationDraft
from ai_dev_agent.infrastructure.persistence.validation_repository import WorkflowRunRepository

SPECIFICATION_CHUNK = [
    "validate_requirements",
    "analyze_repository",
    "technical_specification",
]

DESIGN_CHUNK = [
    "architecture_design",
    "task_breakdown",
]

CODE_CHUNK = [
    "code_generation",
]

FINAL_CHUNK = [
    "unit_tests",
    "traceability_matrix",
    "pull_request",
]

## agent service start here
class AgentWorkflowService:
    def __init__(
        self,
        model: BaseChatModel,
        workflow_run_repository: WorkflowRunRepository,
        github_token: str | None = None,
        trace_log_path: str | Path | None = None,
        
    ) -> None:
        self._graph = build_agent_workflow_graph(
            model,
            github_token,
            trace_log_path,
        )
        self._trace_log_path = trace_log_path
        self._workflow_run_repository = workflow_run_repository
        self.ops = WorkflowOperations(
            model= model,
            github_token= github_token,
            trace_log_path= trace_log_path,
        )

    async def start(
        self,
        validation: StoredRequirementValidation,
        repository_url: str,
    ) -> dict[str, Any]:

        run_id = str(uuid4())

        state: WorkflowState = {
            "run_id": run_id,
            "validation_id": str(validation.validation_id),

            "jira_issue_key": validation.jira_issue_key,
            "confluence_page_id": validation.confluence_page_id,

            "repository_url": repository_url,
            "repository_path": "",
            "repository_context": "",

            "jira_content": validation.jira_content,
            "confluence_content": validation.confluence_content,

            "assessment": validation.assessment,

            "stages": [],
            "artifacts": {},

            "status": "running",
            "current_stage": WorkflowStageType.TECHNICAL_SPECIFICATION,
        }

        state = await self.ops._run_specification_chunk(
            state
        )

        await self._workflow_run_repository.create(
            run_id=UUID(run_id),
            validation_id= str(validation.validation_id),
            current_stage=state["current_stage"],
            status=state["status"],
            workflow_state=state,
        )

        return state


    async def approve(
        self,
        run_id: UUID,
    ) -> dict[str, Any]:
        workflow = await self._workflow_run_repository.get(
            run_id
        )
        if workflow is None:
            raise WorkflowExecutionError(
                "Workflow",
                "Workflow run not found",
            )

        state = cast(
            WorkflowState,
            workflow.workflow_state,
        )
        current_stage = state["current_stage"]

        if state["status"] not in {"awaiting_approval", "running"}:
            raise WorkflowExecutionError(
                "Workflow approval",
                f"Cannot approve a workflow with status {state['status']}.",
            )

        if state["status"] == "running":
            # Resume the stage recorded before its execution began.
            next_stage = current_stage
        else:
            self.ops._set_stage_status(
                state,
                current_stage,
                "completed",
                "approved"
            )
            state["awaiting_approval"] = False

            await self._workflow_run_repository.update(
                run_id,
                current_stage=current_stage,
                status=state["status"],
                workflow_state=state,
            )

            next_stage = self.ops._next_chunk_start(current_stage)
            state["current_stage"] = next_stage
            state["status"] = "running"
            await self._workflow_run_repository.update(
                run_id,
                current_stage=next_stage,
                status="running",
                workflow_state=state,
            )

        try:
            state = await self.ops._execute_from_stage(
                state,
                next_stage,
            )
        except PatchRepairRequiredError as error:

            state["checkpoint"] = {
                "stage": "code_generation",
                "operation": "repair_patch",
                "draft": error.draft.model_dump(),
                "patch_error": error.patch_error,
            }
            state["status"] = "waiting_retry"
            await self._workflow_run_repository.update(
                                                run_id,
                                                current_stage= next_stage,
                                                status=  state["status"],
                                                workflow_state= state,
                                            )
            return state
        
        # persist execution result
        await self._workflow_run_repository.update(
                                    run_id,
                                    current_stage= next_stage,
                                    status=  state["status"],
                                    workflow_state= state,
                                )
        return state

    ## regenerate a workflow stage after approval or rejection
    async def reject(
        self,
        run_id: UUID,
        feedback: str,
    ) -> WorkflowState:

        workflow = await self._workflow_run_repository.get(
                run_id
            )
        if workflow is None:
            raise WorkflowExecutionError(
                "Workflow",
                "Workflow run not found"
            )
        state = cast(
            WorkflowState,
            workflow.workflow_state,
        )   
        state["status"] = "rejected"
        state["regeneration_feedback"] = feedback
        self.ops._set_stage_status(
            state,
            state["current_stage"],
            "completed",
            "rejected",
        )

        await self._workflow_run_repository.update(
            run_id,
            current_stage=state["current_stage"],
            status="rejected",
            workflow_state=state,
        )
        return state

    ## regenerate the current stage of the workflow
    async def regenerate(
        self,
        run_id: UUID,
    ) -> WorkflowState:

        workflow = await self._workflow_run_repository.get(
            run_id
        )

        if workflow is None:
            raise WorkflowExecutionError(
                "Workflow",
                "Workflow run not found"
            )

        state: WorkflowState = (
            workflow.workflow_state
        )

        current_stage = (
            state["current_stage"]
        )

        if current_stage == WorkflowStageType.UNIT_TESTS:
            self._clear_regenerated_stages(
                state,
                ("unit_tests", "traceability_matrix", "pull_request", "git_operations"),
            )
            self._clear_delivery_state(state)
            state = await self.ops.run_finalize_chunk(state)

        elif current_stage == WorkflowStageType.PULL_REQUEST:
            self._clear_regenerated_stages(
                state,
                ("pull_request", "git_operations"),
            )
            self._clear_delivery_state(state)
            state = await self.ops.run_pull_request_chunk(state)

        elif (
            current_stage
            == WorkflowStageType.TECHNICAL_SPECIFICATION
        ):
            self._clear_regenerated_stages(
                state,
                (
                    "technical_specification",
                    "architecture_design",
                    "task_breakdown",
                    "code_generation",
                    "unit_tests",
                    "traceability_matrix",
                    "pull_request",
                    "git_operations",
                ),
            )
            self._clear_delivery_state(state)
            state = await self.ops._run_specification_chunk(
                state
            )

        elif (
            current_stage
            == WorkflowStageType.TASK_BREAKDOWN
        ):
            self._clear_regenerated_stages(
                state,
                (
                    "architecture_design",
                    "task_breakdown",
                    "code_generation",
                    "unit_tests",
                    "traceability_matrix",
                    "pull_request",
                    "git_operations",
                ),
            )
            self._clear_delivery_state(state)
            state = await self.ops.run_design_chunk(
                state
            )

        elif (
            current_stage
            == WorkflowStageType.CODE_GENERATION
        ):
            self._clear_regenerated_stages(
                state,
                (
                    "code_generation",
                    "unit_tests",
                    "traceability_matrix",
                    "pull_request",
                    "git_operations",
                ),
            )
            self._clear_delivery_state(state)
            state = await self.ops.run_code_chunk(
                state
            )

        else:
            raise WorkflowExecutionError(
                f"Cannot regenerate stage ",
                f"{current_stage}"
            )

        state.pop("regeneration_feedback", None)
        await self._workflow_run_repository.update(
            run_id=run_id,
            current_stage=state["current_stage"],
            status=state["status"],
            workflow_state=state,
        )
        return state

    @staticmethod
    def _clear_regenerated_stages(
        state: WorkflowState,
        stage_ids: tuple[str, ...],
    ) -> None:
        state["stages"] = [
            stage
            for stage in state.get("stages", [])
            if stage.get("id") not in stage_ids
        ]
        artifacts = state.get("artifacts", {})
        for stage_id in stage_ids:
            artifacts.pop(stage_id, None)
        if "unit_tests" in stage_ids:
            state.pop("test_execution", None)

    @staticmethod
    def _clear_delivery_state(state: WorkflowState) -> None:
        for key in ("pending_pr_body", "branch_name", "commit_sha", "pr_url"):
            state.pop(key, None)