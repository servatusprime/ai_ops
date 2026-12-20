#!/usr/bin/env python3
"""Resolve GitHub publication checks for closeout without asking the operator.

Uses the effective branch-rules API and legacy protection. An authenticated
provider connector may supply the same responses through --provider-snapshot.
Unknown or stale evidence fails closed. Output is JSON, also valid YAML for
build_closeout_packet.py. Supply independently verified hooks with
--hook-evidence to produce a complete publication preflight.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class EvidenceError(ValueError):
    """Provider evidence is missing, stale or inconsistent."""


PLAN_RESTRICTION = "Upgrade to GitHub Pro or make this repository public to enable this feature."


class FeatureUnavailable(EvidenceError):
    """GitHub explicitly reports the rules feature unavailable for this repository."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise EvidenceError("GitHub API redirect refused")


def credential_api(endpoint: str, *, paginate: bool = False):
    """Use the configured Git credential helper when gh has no usable login."""
    match = re.fullmatch(r"repos/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(/[^?#]*)?", endpoint)
    if not match:
        raise EvidenceError("unsupported GitHub API endpoint")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}
    try:
        result = subprocess.run(
            ["git", "credential", "fill"], input=f"protocol=https\nhost=github.com\npath={match[1]}.git\n\n",
            capture_output=True, text=True, check=False, timeout=30, env=env,
        )
        fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        token = fields.get("password")
        if result.returncode or not token:
            raise EvidenceError("authenticated GitHub credential unavailable")
        opener = build_opener(NoRedirect())
        url = "https://api.github.com/" + endpoint + ("?per_page=100" if paginate else "")
        pages = []
        for _ in range(100):
            request = Request(url, headers={"Authorization": "Bearer " + token,
                                            "Accept": "application/vnd.github+json",
                                            "User-Agent": "ai-ops-publication-preflight"})
            try:
                with opener.open(request, timeout=30) as response:
                    data = json.load(response)
                    link = response.headers.get("Link", "")
            except HTTPError as exc:
                try:
                    message = json.load(exc).get("message", "")
                except (ValueError, AttributeError):
                    message = ""
                if exc.code == 403 and message == PLAN_RESTRICTION:
                    raise FeatureUnavailable(PLAN_RESTRICTION) from exc
                raise EvidenceError(f"GitHub API request failed with HTTP {exc.code}") from exc
            pages.append(data)
            next_page = re.search(r'<([^>]+)>;\s*rel="next"', link) if paginate else None
            if not next_page:
                return pages if paginate else data
            candidate = urlsplit(next_page[1])
            if (candidate.scheme != "https" or candidate.netloc != "api.github.com"
                    or candidate.path != urlsplit(url).path or candidate.fragment):
                raise EvidenceError("unexpected GitHub pagination URL")
            url = next_page[1]
        raise EvidenceError("GitHub API pagination limit exceeded")
    except (OSError, subprocess.SubprocessError, URLError, ValueError) as exc:
        if isinstance(exc, EvidenceError):
            raise
        raise EvidenceError("authenticated GitHub API request unavailable") from exc


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if result.returncode or not result.stdout.strip():
        raise EvidenceError(f"git {' '.join(args)} failed")
    return result.stdout.strip()


def github_repository(remote: str) -> str:
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        remote,
    )
    if not match:
        raise EvidenceError("selected remote is not a supported github.com URL")
    return match.group(1)


def api(endpoint: str, *, paginate: bool = False, protection: bool = False):
    command = ["gh", "api", endpoint]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return credential_api(endpoint, paginate=paginate)
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError):
        if result.returncode:
            return credential_api(endpoint, paginate=paginate)
        raise EvidenceError("GitHub API returned no usable JSON") from None
    if result.returncode:
        if (re.search(r"\b403\b", result.stderr) and isinstance(value, dict)
                and value.get("message") == PLAN_RESTRICTION):
            raise FeatureUnavailable(PLAN_RESTRICTION)
        if (
            protection
            and re.search(r"\b404\b", result.stderr)
            and isinstance(value, dict)
            and value.get("message") == "Branch not protected"
        ):
            return None
        raise EvidenceError("GitHub API request failed; use an authenticated provider snapshot")
    return value


def fetch_snapshot(repository: str, branch: str) -> dict:
    base = f"repos/{repository}"
    encoded = quote(branch, safe="")
    repo = api(base)
    branch_data = api(f"{base}/branches/{encoded}")
    unavailable = False
    try:
        pages = api(f"{base}/rules/branches/{encoded}", paginate=True)
    except FeatureUnavailable:
        if not plan_restriction_eligible(repo, branch_data):
            raise EvidenceError("GitHub plan restriction lacks explicit unprotected branch evidence") from None
        pages = []
        unavailable = True
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise EvidenceError("effective branch rules must be paginated arrays")
    legacy = None if legacy_disabled(branch_data) else api(
        f"{base}/branches/{encoded}/protection", protection=True
    )
    snapshot = {
        "source": "github_rest_plan_restriction" if unavailable else "github_rest_effective_rules",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "repository": repo,
        "branch": branch_data,
        "rules": [rule for page in pages for rule in page],
        "legacy_protection": legacy,
        "legacy_not_protected_response": legacy is None and not legacy_disabled(branch_data),
    }
    if unavailable:
        snapshot["rules_feature_unavailable"] = {"status": 403, "message": PLAN_RESTRICTION}
    return snapshot


def plan_restriction_eligible(repo: dict, branch: dict) -> bool:
    """Require affirmative provider evidence for the narrowly supported plan restriction."""
    return (isinstance(repo, dict) and repo.get("private") is True
            and isinstance(repo.get("owner"), dict) and repo["owner"].get("type") == "User"
            and isinstance(branch, dict) and branch.get("protected") is False and legacy_disabled(branch))


def legacy_disabled(branch: dict) -> bool:
    """The branch response can explicitly report legacy protection disabled."""
    protection = branch.get("protection") if isinstance(branch, dict) else None
    if not isinstance(protection, dict) or protection.get("enabled") is not False:
        return False
    checks = protection.get("required_status_checks")
    return (
        isinstance(checks, dict)
        and checks.get("enforcement_level") == "off"
        and checks.get("contexts") == []
        and checks.get("checks") == []
    )


def rules_from_inventory(snapshot: dict, branch: str, default: str) -> list:
    """Resolve a complete provider ruleset inventory for simple branch conditions.

    A connector can supply detailed rulesets when the effective-rules endpoint
    is unavailable. Unrecognized patterns require the effective-rules API.
    """
    inventory = snapshot.get("rulesets")
    if snapshot.get("ruleset_inventory_complete") is not True or not isinstance(inventory, list):
        raise EvidenceError("complete ruleset inventory is required")

    def matches(pattern: str) -> bool:
        if pattern == "~ALL":
            return True
        if pattern == "~DEFAULT_BRANCH":
            return branch == default
        if not isinstance(pattern, str) or not pattern.startswith("refs/heads/"):
            raise EvidenceError("unsupported ruleset ref condition")
        if any(char in pattern for char in "*?[]{}"):
            raise EvidenceError("ruleset patterns require effective branch rules")
        return pattern == f"refs/heads/{branch}"

    rules = []
    for item in inventory:
        if not isinstance(item, dict) or "enforcement" not in item or "target" not in item:
            raise EvidenceError("ruleset detail is incomplete")
        if item["target"] != "branch" or item["enforcement"] in {"disabled", "evaluate"}:
            continue
        if item["enforcement"] != "active":
            raise EvidenceError("ruleset enforcement is unknown")
        conditions = item.get("conditions")
        if not isinstance(conditions, dict) or set(conditions) != {"ref_name"}:
            raise EvidenceError("additional ruleset conditions require effective branch rules")
        refs = conditions.get("ref_name")
        if not isinstance(refs, dict) or not all(isinstance(refs.get(k), list) for k in ("include", "exclude")):
            raise EvidenceError("ruleset ref conditions are unknown")
        included = [matches(p) for p in refs["include"]]
        excluded = [matches(p) for p in refs["exclude"]]
        if any(included) and not any(excluded):
            if not isinstance(item.get("rules"), list):
                raise EvidenceError("ruleset rules are missing")
            rules.extend(item["rules"])
    return rules


def resolve(snapshot: dict, repository: str, branch: str, now: datetime) -> dict:
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("source"), str):
        raise EvidenceError("provider snapshot needs a source")
    if not snapshot["source"].strip():
        raise EvidenceError("provider snapshot needs a source")
    try:
        observed = datetime.fromisoformat(snapshot["observed_at"].replace("Z", "+00:00"))
        age = now - observed
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise EvidenceError("provider snapshot needs a timezone-qualified timestamp") from exc
    if age < -timedelta(seconds=60) or age > timedelta(minutes=15):
        raise EvidenceError("provider snapshot is stale or dated in the future")
    repo, target, rules = (snapshot.get(key) for key in ("repository", "branch", "rules"))
    if not isinstance(repo, dict) or str(repo.get("full_name", "")).casefold() != repository.casefold():
        raise EvidenceError("provider repository does not match the selected remote")
    if not isinstance(repo.get("default_branch"), str) or not repo["default_branch"].strip():
        raise EvidenceError("provider default branch is unknown")
    if "rulesets" in snapshot:
        rules = rules_from_inventory(snapshot, branch, repo["default_branch"])
    if not isinstance(target, dict) or target.get("name") != branch:
        raise EvidenceError("provider branch does not match the selected base")
    if not isinstance(target.get("protected"), bool) or not isinstance(rules, list):
        raise EvidenceError("branch protection or effective rules are unknown")
    if "rules_feature_unavailable" in snapshot:
        if (snapshot["rules_feature_unavailable"] != {"status": 403, "message": PLAN_RESTRICTION}
                or not plan_restriction_eligible(repo, target) or rules
                or "rulesets" in snapshot or snapshot.get("legacy_protection") is not None):
            raise EvidenceError("GitHub plan restriction evidence is inconsistent")
    if "legacy_protection" not in snapshot:
        raise EvidenceError("legacy protection was not checked")
    legacy = snapshot["legacy_protection"]
    if legacy is None and not legacy_disabled(target) and not snapshot.get("legacy_not_protected_response"):
        raise EvidenceError("legacy protection absence needs provider evidence")
    if legacy is not None and not isinstance(legacy, dict):
        raise EvidenceError("legacy protection is malformed")
    if target["protected"] and not rules and legacy is None:
        raise EvidenceError("protected branch has no verified protection rules")
    methods = {
        method for method, key in (
            ("merge", "allow_merge_commit"),
            ("squash", "allow_squash_merge"),
            ("rebase", "allow_rebase_merge"),
        ) if repo.get(key) is True
    }
    if any(not isinstance(repo.get(key), bool) for key in (
        "allow_merge_commit", "allow_squash_merge", "allow_rebase_merge"
    )) or not methods:
        raise EvidenceError("repository merge methods are unknown or empty")
    checks: set[str] = set()

    def add_contexts(items):
        if not isinstance(items, list):
            raise EvidenceError("required status checks are malformed")
        for item in items:
            context = item.get("context") if isinstance(item, dict) else item
            if not isinstance(context, str) or not context.strip():
                raise EvidenceError("required status check has no context")
            checks.add(context)

    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
            raise EvidenceError("effective rule is malformed")
        if rule["type"] not in {
            "deletion", "non_fast_forward", "required_linear_history", "pull_request",
            "required_status_checks", "creation", "update", "required_signatures",
            "commit_message_pattern", "commit_author_email_pattern",
            "committer_email_pattern", "branch_name_pattern",
        }:
            raise EvidenceError(f"additional required rule needs explicit verification: {rule['type']}")
        params = rule.get("parameters", {})
        if not isinstance(params, dict):
            raise EvidenceError("effective rule parameters are malformed")
        if rule["type"] == "required_status_checks":
            add_contexts(params.get("required_status_checks"))
        if rule["type"] == "pull_request" and "allowed_merge_methods" in params:
            allowed = params["allowed_merge_methods"]
            if not isinstance(allowed, list) or not all(isinstance(m, str) for m in allowed):
                raise EvidenceError("rule merge methods are malformed")
            methods.intersection_update(allowed)
    if legacy is not None:
        if "required_status_checks" not in legacy:
            raise EvidenceError("legacy required checks are unknown")
        status = legacy["required_status_checks"]
        if status is not None:
            if not isinstance(status, dict):
                raise EvidenceError("legacy required checks are malformed")
            if "contexts" not in status and "checks" not in status:
                raise EvidenceError("legacy required check contexts are unknown")
            for key in ("contexts", "checks"):
                if key in status:
                    add_contexts(status[key])
    if not methods:
        raise EvidenceError("no permitted merge method remains")
    digest = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "publication_route": "pr_required" if target["protected"] or rules or legacy is not None else "direct",
        "protected_default_branch": repo.get("default_branch"),
        "base_branch": branch,
        "required_status_checks": sorted(checks),
        "allowed_merge_methods": sorted(methods),
        "provider_evidence": {
            "repository": repository,
            "source": snapshot["source"],
            "observed_at": snapshot["observed_at"],
            "snapshot_sha256": digest,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--base", help="Base branch; defaults to the provider default branch")
    parser.add_argument("--provider-snapshot", type=Path)
    parser.add_argument("--hook-evidence", type=Path, help="Verified hook_runtime JSON")
    parser.add_argument("--merge-method", choices=("merge", "squash", "rebase"))
    args = parser.parse_args()
    try:
        repository = github_repository(git(args.repo_root, "remote", "get-url", args.remote))
        head = git(args.repo_root, "branch", "--show-current")
        if args.provider_snapshot:
            snapshot = json.loads(args.provider_snapshot.read_text(encoding="utf-8"))
            default = snapshot.get("repository", {}).get("default_branch")
        else:
            default = api(f"repos/{repository}").get("default_branch")
        base = args.base or default
        if not isinstance(base, str) or not base.strip():
            raise EvidenceError("provider default branch is unknown")
        if not args.provider_snapshot:
            snapshot = fetch_snapshot(repository, base)
        result = resolve(snapshot, repository, base, datetime.now(timezone.utc))
        result.update(head_branch=head, selected_remote=args.remote)
        methods = result["allowed_merge_methods"]
        selected = args.merge_method or ("squash" if "squash" in methods else None)
        if selected is None and len(methods) == 1:
            selected = methods[0]
        if selected not in methods:
            raise EvidenceError("select an allowed merge method with --merge-method")
        result["selected_merge_method"] = selected
        if args.hook_evidence:
            hook = json.loads(args.hook_evidence.read_text(encoding="utf-8"))
            if not isinstance(hook, dict) or any(
                hook.get(key) != "verified" for key in ("status", "pre_commit", "commit_msg")
            ) or not isinstance(hook.get("evidence"), str) or not hook["evidence"].strip():
                raise EvidenceError("hook runtime evidence is not verified")
            result["hook_runtime"] = hook
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (EvidenceError, OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"publication checks unavailable: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
