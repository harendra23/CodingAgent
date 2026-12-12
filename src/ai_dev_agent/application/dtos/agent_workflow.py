from enum import StrEnum
import re
from typing import Literal
from uuid import UUID
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

from ai_dev_agent.application.dtos.requirements_validation import RequirementsAssessment


class AgentWorkflowRequest(BaseModel):
    validation_id: UUID
    repository_url: str = Field(min_length=1, max_length=500)

    @field_validator("repository_url")
    @classmethod
    def validate_repository_url(cls, value: str) -> str:
        parsed = urlsplit(value.strip())
        parts = parsed.path.strip("/").split("/")
        if (
            parsed.scheme != "https"
            or parsed.hostname != "github.com"
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or len(parts) != 2
            or parts[0] in {".", ".."}
            or parts[1].removesuffix(".git") in {".", ".."}
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[0])
            or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:\.git)?", parts[1])
        ):
            raise ValueError("Repository URL must be an HTTPS GitHub owner/repository URL")
        return value.strip().rstrip("/")


class GeneratedFile(BaseModel):
    path: str
    content: str

class CodeGenerationDraft(BaseModel):
    summary: str
    files: list[GeneratedFile] = Field(default_factory=list)


class WorkflowArtifactSection(BaseModel):
    heading: str
    summary: str | None = None
    items: list[str] = Field(default_factory=list)


class TraceabilityRow(BaseModel):
    requirement: str
    implementation: str
    verification: str
    status: str


class WorkflowArtifact(BaseModel):
    summary: str
    sections: list[WorkflowArtifactSection] = Field(default_factory=list)
    mermaid_diagram: str | None = None
    traceability_rows: list[TraceabilityRow] = Field(default_factory=list)


class WorkflowStage(BaseModel): 
    id: str
    name: str
    status: Literal[
        "pending",
        "completed",
        "blocked",
        "skipped"
    ]
    approval_status: str = "pending"
    output: str | None = None
    artifact: WorkflowArtifact | None = None
    code_diff: str | None = None

class WorkflowStageType(StrEnum):
    TECHNICAL_SPECIFICATION = (
        "technical_specification"
    )

    TASK_BREAKDOWN = (
        "task_breakdown"
    )

    CODE_GENERATION = (
        "code_generation"
    )

    UNIT_TESTS = "unit_tests"

    GIT_BRANCH = "git_branch"
    GIT_COMMIT = "git_commit"
    GIT_PUSH = "git_push"
    GIT_OPERATIONS = "git_operations"

    PULL_REQUEST = "pull_request"

    COMPLETED = "completed"

class AgentWorkflowResponse(BaseModel):
    run_id: UUID
    validation_id: UUID
    jira_issue_key: str
    confluence_page_id: str
    current_stage: str
    status: Literal["awaiting_approval",
        "completed",
        "blocked",
        "rejected",
        "running",
        "skipped",
        "failed",
        "pending",
        "in_progress",
        "technical_specification",
        "task_breakdown",
        "code_generation",
        "approval_required",
        "awaiting_feedback",
        "awaiting_review",
        "awaiting_merge",
        "awaiting_deployment",
        "awaiting_testing",
        "awaiting_verification",
        "awaiting_documentation",
        "awaiting_release",
        "awaiting_signoff",
        "awaiting_validation",
        "awaiting_confirmation",
        "awaiting_completion",
        "awaiting_finalization",
        "awaiting_closure",
        "awaiting_approval_from_stakeholders",
        "awaiting_approval_from_team_lead",
        "approved"]
    assessment: RequirementsAssessment
    stages: list[WorkflowStage]

class RejectWorkflowRequest(BaseModel):
    feedback: str

class WorkflowActionResponse(BaseModel):
    run_id: UUID
    current_stage: str
    status: str
    approval_required: bool
    stages: list[WorkflowStage]
    branch_name: str | None = None
    commit_sha: str | None = None
    pr_url: str | None = None
    completion_message: str | None = None    
