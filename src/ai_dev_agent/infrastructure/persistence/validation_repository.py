import datetime
from select import select
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ai_dev_agent.application.dtos.requirements_validation import (
    RequirementsAssessment,
    StoredRequirementValidation,
)

from ai_dev_agent.infrastructure.persistence.models import RequirementValidationModel, WorkflowRunModel


class RequirementValidationRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def create(
        self,
        jira_issue_key: str,
        confluence_page_id: str,
        assessment: RequirementsAssessment,
        jira_content: str,
        confluence_content: str,
    ) -> StoredRequirementValidation:
        
        record = RequirementValidationModel(
            jira_issue_key=jira_issue_key,
            confluence_page_id=confluence_page_id,
            assessment=assessment.model_dump(mode="json"),
            jira_content=jira_content,
            confluence_content=confluence_content,
        )

        async with self._sessions() as session:
            session.add(record)
            await session.commit()
            await session.refresh(record)
        return self._to_dto(record)

    async def get(self, validation_id: UUID) -> StoredRequirementValidation | None:
        async with self._sessions() as session:
            record = await session.get(RequirementValidationModel, validation_id)
        if record is None:
            return None
        return self._to_dto(record)

    @staticmethod
    def _to_dto(record: RequirementValidationModel) -> StoredRequirementValidation:
        return StoredRequirementValidation(
            validation_id=record.id,
            jira_issue_key=record.jira_issue_key,
            confluence_page_id=record.confluence_page_id,
            assessment=record.assessment,
            jira_content=record.jira_content,
            confluence_content=record.confluence_content,
        )


class WorkflowRunRepository:
    def __init__(
        self,
        session_factory: callable,
    ) -> None:
        self._session_factory = session_factory

    ## call by service.start(...) to save the workflow run state to the database
    async def create(
        self,
        run_id: UUID,
        validation_id: UUID,
        current_stage: str,
        status: str,
        workflow_state: dict[str, any],
    ) -> None:
        async with self._session_factory() as session:
            run = WorkflowRunModel(
                run_id=run_id,
                validation_id=validation_id,
                current_stage=current_stage,
                status=status,
                workflow_state= jsonable_encoder(workflow_state),
            )
            session.add(run)
            await session.commit()

    ### call by service.get(...) to retrieve the workflow run state from the database
    async def get(
        self,
        run_id: UUID,
    ) -> WorkflowRunModel | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(WorkflowRunModel)
                .where(
                    WorkflowRunModel.run_id == run_id
                )
            )
            return result.scalar_one_or_none()
    
    async def exists(
        self,
        run_id: UUID,
    ) -> bool:
        workflow = await self.get(run_id)
        return workflow is not None
    
    async def update(
        self,
        run_id: UUID,
        *,
        current_stage: str,
        status: str,
        workflow_state: dict[str, any],
    ) -> None:
        async with self._session_factory() as session:
            workflow = await session.get(
                WorkflowRunModel,
                run_id,
            )
            if workflow is None:
                raise ValueError(
                    f"Workflow not found: {run_id}"
                )

            workflow.current_stage = current_stage
            workflow.status = status
            workflow.workflow_state = jsonable_encoder(workflow_state)
            workflow.updated_at = datetime.datetime.utcnow()
            await session.commit()

    async def update_state(
        self,
        run_id: UUID,
        workflow_state: dict[str, any],
    ) -> None:
        async with self._session_factory() as session:
            workflow = await session.get(
                WorkflowRunModel,
                run_id,
            )
            if workflow is None:
                raise ValueError(
                    f"Workflow not found: {run_id}"
                )
            workflow.workflow_state = jsonable_encoder(workflow_state)
            await session.commit()

    async def approve_stage(
        self,
        run_id: UUID,
        stage_name: str,
    ) -> None:
        async with self._session_factory() as session:
            workflow = await session.get(
                WorkflowRunModel,
                run_id,
            )
            if workflow is None:
                raise ValueError(
                    f"Workflow not found: {run_id}"
                )
            state = workflow.workflow_state

            for stage in state["stages"]:
                if stage["name"] == stage_name:
                    stage["status"] = "approved"
                    break
            workflow.workflow_state = state
            await session.commit()

    async def reject_stage(
        self,
        run_id: UUID,
        stage_name: str,
    ) -> None:
        async with self._session_factory() as session:
            workflow = await session.get(
                WorkflowRunModel,
                run_id,
            )

            if workflow is None:
                raise ValueError(
                    f"Workflow not found: {run_id}"
                )

            state = workflow.workflow_state

            for stage in state["stages"]:
                if stage["name"] == stage_name:
                    stage["status"] = "rejected"
                    break

            workflow.status = "rejected"
            workflow.workflow_state = state
            await session.commit()       

    ## call by service.get_state(...) to retrieve the workflow run state from the database
    ## approve()
    ## resume()
    ## regenerate()
    async def get_state(
        self,
        run_id: UUID,
    ) -> dict[str, any]:
        workflow = await self.get(run_id)

        if workflow is None:
            raise ValueError(
                f"Workflow not found: {run_id}"
            )
        return workflow.workflow_state            

    ### call by service.delete(...) to delete the workflow run state from the database
    async def delete(
        self,
        run_id: UUID,
    ) -> None:
        async with self._session_factory() as session:
            workflow = await session.get(
                WorkflowRunModel,
                run_id,
            )
            if workflow is None:
                return
            await session.delete(workflow)
            await session.commit()    