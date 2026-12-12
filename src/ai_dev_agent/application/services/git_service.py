from __future__ import annotations

import re
import subprocess
from pathlib import Path

from fastapi import logger

from ai_dev_agent.config import Settings


class GitService:
    def __init__(
        self,
        settings: Settings,
    ):
        self.settings = settings

    @staticmethod
    def _run(
        repo_path: Path,
        *args: str,
    ) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=repo_path,
            check=True,
            capture_output=True,
            text=True,
        )

        return result.stdout.strip()

    @staticmethod
    def slugify(
        text: str,
    ) -> str:
        text = text.lower()
        text = re.sub(r"[^a-z0-9]+", "-", text)
        return text.strip("-")

    def configure_git_identity(
        self,
        repo_path: Path,
    ) -> None:
        if self.settings.git_user_name:
            self._run(
                repo_path,
                "config",
                "user.name",
                self.settings.git_user_name,
            )

        if self.settings.git_user_email:
            self._run(
                repo_path,
                "config",
                "user.email",
                self.settings.git_user_email,
            )

    def create_branch(
        self,
        repo_path: Path,
        jira_key: str,
        title: str,
    ) -> str:
        branch_name = (
            f"{self.settings.git_branch_prefix}/"
            f"{jira_key.lower()}-"
            f"{self.slugify(title)}"
        )

        #
        # 1. LOCAL BRANCH EXISTS -> use it
        #
        local_result = subprocess.run(
            [
                "git",
                "rev-parse",
                "--verify",
                branch_name,
            ],
            cwd=repo_path,
            capture_output=True,
            text=True,
        )

        if local_result.returncode == 0:
            self._run(
                repo_path,
                "checkout",
                branch_name,
            )

            print(f"Using existing local branch: {branch_name}")
            return branch_name

        #
        # 2. REMOTE BRANCH EXISTS -> fetch and use it
        #
        remote_result = subprocess.run(
            [
                "git",
                "ls-remote",
                "--heads",
                "origin",
                branch_name,
            ],
            cwd=repo_path,
            capture_output=True,
            text=True,
        )

        if remote_result.stdout.strip():
            self._run(
                repo_path,
                "fetch",
                "origin",
                branch_name,
            )

            self._run(
                repo_path,
                "checkout",
                "-b",
                branch_name,
                "FETCH_HEAD",
            )

            print(f"Using existing remote branch: {branch_name}")
            return branch_name

        #
        # 3. CREATE NEW BRANCH
        #
        self._run(
            repo_path,
            "checkout",
            "-b",
            branch_name,
        )

        print(f"Created branch: {branch_name}")
        return branch_name

    def stage_files(
        self,
        repo_path: Path,
        files: list[str],
    ) -> None:
        if not files:
            raise ValueError(
                "No files supplied for staging."
            )

        self._run(
            repo_path,
            "add",
            "--all",
        )

        # print(
        #     f"Staged {len(files)} files"
        # )

    def commit_changes(
        self,
        repo_path: Path,
        jira_key: str,
        title: str,
    ) -> str:
        commit_message = (
            f"[{jira_key}] {title}"
        )
        print(
            f"Committing changes to the repository: {repo_path}"
        )
        status = self._run(
            repo_path,
            "status",
            "--porcelain",
        )
        print("STATUS BEFORE COMMIT:")
        print(status)
        
        if not status.strip():
            print("No changes to commit, skipping commit stage")

            commit_sha = self._run(
                repo_path,
                "rev-parse",
                "HEAD",
            )
            return commit_sha

        self._run(
            repo_path,
            "commit",
            "-m",
            commit_message,
        )

        commit_sha = self._run(
            repo_path,
            "rev-parse",
            "HEAD",
        )
        print(
            f"Created commit {commit_sha}"
        )
        return commit_sha

    def push_branch(
        self,
        repo_path: Path,
        branch_name: str,
    ) -> None:
        self._run(
            repo_path,
            "push",
            "-u",
            "origin",
            branch_name,
        )

        print(
            f"Pushing changes to the repository: {repo_path}"
        )
        print(
            f"Pushed branch {branch_name}"
        )


    def get_current_branch(
        self,
        repo_path: Path,
    ) -> str:
        return self._run(
            repo_path,
            "branch",
            "--show-current",
        )

    def has_changes(
        self,
        repo_path: Path,
    ) -> bool:
        status = self._run(
            repo_path,
            "status",
            "--porcelain",
        )

        return bool(status)

    def checkout_default_branch(
        self,
        repo_path: Path,
    ) -> None:
        self._run(
            repo_path,
            "checkout",
            self.settings.git_default_branch,
        )

    def commit_and_push(
        self,
        repo_path: Path,
        jira_key: str,
        title: str,
        files: list[str],
    ) -> tuple[str, str]:
        self.configure_git_identity(
            repo_path,
        )

        branch_name = self.create_branch(
            repo_path=repo_path,
            jira_key=jira_key,
            title=title,
        )

        self.stage_files(
            repo_path=repo_path,
            files=files,
        )

        commit_sha = self.commit_changes(
            repo_path=repo_path,
            jira_key=jira_key,
            title=title,
        )

        self.push_branch(
            repo_path=repo_path,
            branch_name=branch_name,
        )

        return (
            branch_name,
            commit_sha,
        )