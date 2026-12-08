from github import Github

from ai_dev_agent.config import Settings

class GitHubService:
    def __init__(
        self,
        settings: Settings,
    ):
        self.settings = settings

    def create_draft_pr(
        self,
        repository: str,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str | None = None,
    ) -> str:
        if not self.settings.github_token:
            raise ValueError(
                "GITHUB_TOKEN is not configured."
            )

        github = Github(
            self.settings.github_token
        )

        repo = github.get_repo(
            repository
        )

        target_base = (
            base_branch
            or self.settings.git_default_branch
        )
        # Idempotent lookup
        for pr in repo.get_pulls(
            state="open",
            base=target_base,
        ):
            if pr.head.ref == head_branch:
                print(
                    f"Using existing PR: {pr.html_url}"
                )
                return pr.html_url

        pull_request = repo.create_pull(
            title=title,
            body=body,
            head=head_branch,
            base=(
                base_branch
                or self.settings.git_default_branch
            ),
            draft=True,
        )

        return pull_request.html_url