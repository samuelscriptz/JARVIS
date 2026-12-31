"""
J.A.R.V.I.S. Tool — GitHub Integration
Allows creating and listing issues, and opening PRs using the GitHub API.
"""

from __future__ import annotations

import requests
import config
from tools.base import register_tool


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    return headers


@register_tool(
    name="list_github_issues",
    description="List issues in a GitHub repository.",
    parameters={
        "owner": {
            "type": "str",
            "description": "The GitHub repository owner (username or organization).",
            "required": True,
        },
        "repo": {
            "type": "str",
            "description": "The name of the repository.",
            "required": True,
        },
        "state": {
            "type": "str",
            "description": "State of issues to return. Can be: open, closed, all. Defaults to 'open'.",
            "required": False,
        },
    },
)
def list_github_issues(owner: str, repo: str, state: str = "open") -> str:
    if not config.GITHUB_TOKEN:
        return "Error: GITHUB_TOKEN is not configured in your .env file."

    url = f"https://api.github.com/repos/{owner}/{repo}/issues"
    params = {"state": state, "per_page": 10}

    try:
        response = requests.get(url, headers=_headers(), params=params, timeout=15)
        if response.status_code != 200:
            return f"GitHub API error (HTTP {response.status_code}): {response.text}"

        issues = response.json()
        if not issues:
            return f"No issues found in {owner}/{repo} matching state '{state}'."

        lines: list[str] = [f"Recent issues in {owner}/{repo} ({state}):"]
        for issue in issues:
            # Pull requests are returned in the issues API, check for pull_request field
            is_pr = "pull_request" in issue
            type_str = "PR" if is_pr else "Issue"
            lines.append(
                f"- #{issue.get('number')} {issue.get('title')} [{type_str} by {issue.get('user', {}).get('login')}]\n"
                f"  Link: {issue.get('html_url')}"
            )

        return "\n".join(lines)

    except Exception as exc:
        return f"GitHub request failed: {exc}"


@register_tool(
    name="create_github_issue",
    description="Create a new issue in a GitHub repository.",
    parameters={
        "owner": {
            "type": "str",
            "description": "The GitHub repository owner (username or organization).",
            "required": True,
        },
        "repo": {
            "type": "str",
            "description": "The name of the repository.",
            "required": True,
        },
        "title": {
            "type": "str",
            "description": "The title of the issue.",
            "required": True,
        },
        "body": {
            "type": "str",
            "description": "The body content of the issue.",
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def create_github_issue(owner: str, repo: str, title: str, body: str) -> str:
    if not config.GITHUB_TOKEN:
        return "Error: GITHUB_TOKEN is not configured in your .env file."

    url = f"https://api.github.com/repos/{owner}/{repo}/issues"
    payload = {"title": title, "body": body}

    try:
        response = requests.post(url, headers=_headers(), json=payload, timeout=15)
        if response.status_code == 201:
            issue_data = response.json()
            return (
                f"Successfully created Issue #{issue_data.get('number')}: {title}\n"
                f"URL: {issue_data.get('html_url')}"
            )
        return f"GitHub API error (HTTP {response.status_code}): {response.text}"

    except Exception as exc:
        return f"GitHub request failed: {exc}"


@register_tool(
    name="create_github_pr",
    description="Create a new Pull Request in a GitHub repository.",
    parameters={
        "owner": {
            "type": "str",
            "description": "The GitHub repository owner (username or organization).",
            "required": True,
        },
        "repo": {
            "type": "str",
            "description": "The name of the repository.",
            "required": True,
        },
        "title": {
            "type": "str",
            "description": "The title of the pull request.",
            "required": True,
        },
        "head": {
            "type": "str",
            "description": "The name of the branch where your changes are implemented (e.g. 'feature-branch').",
            "required": True,
        },
        "base": {
            "type": "str",
            "description": "The name of the branch you want your changes pulled into (e.g. 'main').",
            "required": True,
        },
        "body": {
            "type": "str",
            "description": "The description/body of the pull request.",
            "required": True,
        },
    },
    risk_level="confirm-required",
)
def create_github_pr(owner: str, repo: str, title: str, head: str, base: str, body: str) -> str:
    if not config.GITHUB_TOKEN:
        return "Error: GITHUB_TOKEN is not configured in your .env file."

    url = f"https://api.github.com/repos/{owner}/{repo}/pulls"
    payload = {"title": title, "head": head, "base": base, "body": body}

    try:
        response = requests.post(url, headers=_headers(), json=payload, timeout=15)
        if response.status_code == 201:
            pr_data = response.json()
            return (
                f"Successfully created Pull Request #{pr_data.get('number')}: {title}\n"
                f"URL: {pr_data.get('html_url')}"
            )
        return f"GitHub API error (HTTP {response.status_code}): {response.text}"

    except Exception as exc:
        return f"GitHub request failed: {exc}"
