from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, logger
from sqlalchemy.exc import SQLAlchemyError

from ai_dev_agent.application.dtos.agent_workflow import (
    AgentWorkflowRequest,
    AgentWorkflowResponse,
    RejectWorkflowRequest,
    WorkflowActionResponse,
)
# from ai_dev_agent.application.services.agent_workflow_service import (
#     AgentWorkflowService,
#     WorkflowExecutionError,
# )

from ai_dev_agent.application.services.agent_workflow_chunks_run import (
    AgentWorkflowService,
    WorkflowExecutionError,
)

from ai_dev_agent.application.services.agent_workflow_service_operations import  WorkflowState

from ai_dev_agent.config import get_settings
from ai_dev_agent.infrastructure.llm.provider_factory import create_chat_model
from ai_dev_agent.infrastructure.persistence.database import get_session_factory
from ai_dev_agent.infrastructure.persistence.validation_repository import (
    RequirementValidationRepository,
    WorkflowRunRepository,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["workflow"])

def get_validation_repository() -> RequirementValidationRepository:
    settings = get_settings()
    return RequirementValidationRepository(get_session_factory(settings.database_url))

def get_workflow_run_repository() -> WorkflowRunRepository:
    settings = get_settings()
    return WorkflowRunRepository(get_session_factory(settings.database_url))

def get_workflow_service( workflow_run_repository: Annotated[
        WorkflowRunRepository,
        Depends(get_workflow_run_repository),
    ],
) -> AgentWorkflowService:
        settings = get_settings()
        try:
            model = create_chat_model(settings)
        except ValueError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        return AgentWorkflowService(
            model,
            workflow_run_repository = workflow_run_repository,
            github_token=getattr(settings, "github_token", None),
            trace_log_path=getattr(settings, "trace_log_path", None),
        )

@router.post("/start", response_model=AgentWorkflowResponse)
async def start_workflow(
    request: AgentWorkflowRequest,
    service: Annotated[AgentWorkflowService, Depends(get_workflow_service)],
    repository: Annotated[
        RequirementValidationRepository,
        Depends(get_validation_repository),
    ],
) -> AgentWorkflowResponse:
    try:
        validation = await repository.get(request.validation_id)
    except SQLAlchemyError as error:
        raise HTTPException(
            status_code=503,
            detail="Unable to load cached validation. Check the database migration and DATABASE_URL.",
        ) from error
    if validation is None:
        raise HTTPException(
            status_code=404,
            detail="Validation ID was not found. Run requirement validation again.",
        )

    try:
       ## result = await service.run(validation, request.repository_url)
        result = await service.start(validation, request.repository_url)   
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except WorkflowExecutionError as error:
        #raise HTTPException(status_code=502, detail=str(error)) from error
        raise HTTPException(
            status_code=502,
            detail=f"{type(error).__name__}: {error}"
        ) from error
    
    except Exception as error:
        #raise HTTPException(status_code=502, detail=str(error)) from error
        raise HTTPException(
                status_code=502,
                detail=f"{type(error).__name__}: {error}"
            ) from error
    return AgentWorkflowResponse(**result)

@router.post("/{run_id}/approve", response_model=WorkflowActionResponse,)
async def approve_workflow(
    run_id: UUID,
    service: Annotated[
        AgentWorkflowService,
        Depends(get_workflow_service),
    ],
) -> WorkflowActionResponse:

    try:
        state = await service.approve(run_id)
    except WorkflowExecutionError as error:
        raise HTTPException(
            status_code=502,
            detail=f"{type(error).__name__}: {error}",
        ) from error

    response = WorkflowActionResponse(
        run_id=UUID(state["run_id"]),
        status=state["status"],
        current_stage=state["current_stage"],
        approval_required=(
            state["status"] == "awaiting_approval"
        ),
        stages=state["stages"],
        
    ) 
    if state["status"] == "completed":
        response.branch_name = state.get("branch_name")
        response.commit_sha = state.get("commit_sha")
        response.pr_url = state.get("pr_url")
        response.completion_message = (
            "Workflow completed successfully. "
            "Please review and merge the Pull Request before starting another task."
        )
        
    return response

@router.post("/{run_id}/regenerate", response_model=WorkflowActionResponse)
async def regenerate_workflow(
    run_id: UUID,
    service: Annotated[
        AgentWorkflowService,
        Depends(get_workflow_service),
    ],
) -> AgentWorkflowResponse:

    state = await service.regenerate(run_id)

    return WorkflowActionResponse(
        run_id=UUID(state["run_id"]),
        current_stage=state["current_stage"],
        status=state["status"],
        approval_required=(
            state["status"] == "awaiting_approval"
        ),
        stages=state["stages"],
        branch_name=state.get("branch_name"),
        commit_sha=state.get("commit_sha"),
        pr_url=state.get("pr_url"),
    )

@router.post("/{run_id}/reject",response_model=WorkflowActionResponse,)
async def reject_workflow(
    run_id: UUID,
    request: RejectWorkflowRequest,
    service: Annotated[
        AgentWorkflowService,
        Depends(get_workflow_service),
    ],
) -> WorkflowActionResponse:

    state = await service.reject(
        run_id,
        request.feedback,
    )

    return WorkflowActionResponse(
        run_id=UUID(state["run_id"]),
        status=state["status"],
        current_stage=state["current_stage"],
        approval_required=False,
        stages=state["stages"],
    ) 