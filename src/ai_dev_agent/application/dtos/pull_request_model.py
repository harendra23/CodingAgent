from dataclasses import dataclass

@dataclass(slots=True)
class PullRequestContent:
    title: str
    summary: str
    changed_files: list[str]
    test_summary: str | None = None
    test_evidence: str | None = None
    risks: list[str] | None = None

    head_branch: str = ""
    base_branch: str = "main"