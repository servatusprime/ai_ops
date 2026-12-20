"""Regression tests for provider-backed publication check resolution."""
from __future__ import annotations

import importlib.util
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "resolve_publication_checks", ROOT / "00_Admin/scripts/resolve_publication_checks.py"
)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PublicationChecksTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        self.snapshot = {
            "source": "authenticated connector",
            "observed_at": self.now.isoformat(),
            "repository": {
                "full_name": "owner/repo",
                "default_branch": "main",
                "allow_merge_commit": False,
                "allow_squash_merge": True,
                "allow_rebase_merge": False,
            },
            "branch": {
                "name": "main",
                "protected": True,
                "protection": {
                    "enabled": False,
                    "required_status_checks": {
                        "enforcement_level": "off", "contexts": [], "checks": []
                    },
                },
            },
            "ruleset_inventory_complete": True,
            "rulesets": [{
                "target": "branch",
                "enforcement": "active",
                "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
                "rules": [
                    {"type": "pull_request", "parameters": {"allowed_merge_methods": ["squash"]}},
                    {"type": "required_status_checks", "parameters": {
                        "required_status_checks": [{"context": "lint", "integration_id": 123}]
                    }},
                ],
            }],
            "legacy_protection": None,
        }

    def resolve(self):
        return MODULE.resolve(self.snapshot, "owner/repo", "main", self.now)

    def test_ruleset_checks_and_methods(self):
        result = self.resolve()
        self.assertEqual(result["required_status_checks"], ["lint"])
        self.assertEqual(result["allowed_merge_methods"], ["squash"])
        self.assertEqual(result["publication_route"], "pr_required")
        self.assertEqual(len(result["provider_evidence"]["snapshot_sha256"]), 64)

    def test_stale_or_future_snapshot_rejected(self):
        for offset in (-timedelta(minutes=16), timedelta(minutes=2)):
            self.snapshot["observed_at"] = (self.now + offset).isoformat()
            with self.assertRaises(MODULE.EvidenceError):
                self.resolve()

    def test_incomplete_inventory_and_unsupported_patterns_rejected(self):
        self.snapshot["ruleset_inventory_complete"] = False
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()
        self.snapshot["ruleset_inventory_complete"] = True
        self.snapshot["rulesets"][0]["conditions"]["ref_name"]["include"] = ["refs/heads/release/*"]
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()

    def test_legacy_checks_are_combined_and_unknown_legacy_rejected(self):
        self.snapshot["branch"]["protection"]["enabled"] = True
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()
        self.snapshot["legacy_protection"] = {
            "required_status_checks": {"contexts": ["tests"], "checks": [{"context": "lint"}]}
        }
        self.assertEqual(self.resolve()["required_status_checks"], ["lint", "tests"])

    def test_excluded_and_inactive_rulesets_do_not_apply(self):
        self.snapshot["rulesets"][0]["conditions"]["ref_name"]["exclude"] = ["~DEFAULT_BRANCH"]
        self.snapshot["branch"]["protected"] = False
        self.assertEqual(self.resolve()["required_status_checks"], [])
        self.assertEqual(self.resolve()["publication_route"], "direct")
        self.snapshot["rulesets"][0]["conditions"]["ref_name"]["exclude"] = []
        self.snapshot["rulesets"][0]["enforcement"] = "evaluate"
        self.assertEqual(self.resolve()["required_status_checks"], [])

    def test_wrong_repo_branch_and_unknown_checks_rejected(self):
        with self.assertRaises(MODULE.EvidenceError):
            MODULE.resolve(self.snapshot, "other/repo", "main", self.now)
        with self.assertRaises(MODULE.EvidenceError):
            MODULE.resolve(self.snapshot, "owner/repo", "other", self.now)
        self.snapshot["rulesets"][0]["rules"][1]["parameters"] = {}
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()

    def test_unknown_rules_and_conditions_fail_closed(self):
        rule = self.snapshot["rulesets"][0]["rules"]
        rule.append({"type": "required_code_scanning_results", "parameters": {}})
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()
        rule.pop()
        self.snapshot["rulesets"][0]["conditions"]["other"] = {}
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()

    def test_remote_url_parsing(self):
        for url in (
            "https://github.com/owner/repo.git",
            "git@github.com:owner/repo.git",
            "ssh://git@github.com/owner/repo",
        ):
            self.assertEqual(MODULE.github_repository(url), "owner/repo")
        with self.assertRaises(MODULE.EvidenceError):
            MODULE.github_repository("https://example.com/owner/repo")

    def test_explicit_plan_restriction_requires_personal_private_unprotected_branch(self):
        self.snapshot["repository"].update(private=True, owner={"type": "User"})
        self.snapshot["branch"]["protected"] = False
        del self.snapshot["rulesets"]
        self.snapshot.pop("ruleset_inventory_complete")
        self.snapshot["rules"] = []
        self.snapshot["rules_feature_unavailable"] = {"status": 403, "message": MODULE.PLAN_RESTRICTION}
        self.assertEqual(self.resolve()["publication_route"], "direct")
        for section, key, value in (
            ("repository", "private", False), ("repository", "owner", {"type": "Organization"}),
            ("branch", "protected", True), ("branch", "protection", {"enabled": True}),
            ("rules_feature_unavailable", "message", "Resource not accessible"),
            ("rules_feature_unavailable", "status", 401),
        ):
            original = self.snapshot[section][key]
            self.snapshot[section][key] = value
            with self.assertRaises(MODULE.EvidenceError):
                self.resolve()
            self.snapshot[section][key] = original
        self.snapshot["rules"] = [{"type": "pull_request"}]
        with self.assertRaises(MODULE.EvidenceError):
            self.resolve()

    def test_snapshot_only_recovers_explicit_rules_endpoint_restriction(self):
        repo = {"private": True, "owner": {"type": "User"}}
        branch = dict(self.snapshot["branch"], protected=False)
        def api(endpoint, **kwargs):
            if endpoint == "repos/owner/repo":
                return repo
            if endpoint.endswith("/branches/main") and "/rules/" not in endpoint:
                return branch
            raise MODULE.FeatureUnavailable(MODULE.PLAN_RESTRICTION)
        with mock.patch.object(MODULE, "api", side_effect=api):
            result = MODULE.fetch_snapshot("owner/repo", "main")
            self.assertEqual(result["rules"], [])
            self.assertEqual(result["rules_feature_unavailable"]["status"], 403)
        branch["protected"] = True
        with mock.patch.object(MODULE, "api", side_effect=api), self.assertRaises(MODULE.EvidenceError):
            MODULE.fetch_snapshot("owner/repo", "main")

    def test_other_provider_errors_do_not_become_empty_rules(self):
        with mock.patch.object(MODULE, "api", side_effect=[{}, self.snapshot["branch"],
                                                         MODULE.EvidenceError("HTTP 403")]):
            with self.assertRaises(MODULE.EvidenceError):
                MODULE.fetch_snapshot("owner/repo", "main")

    def test_gh_plan_error_requires_exact_message_and_status(self):
        for status, message, expected in (
            ("403", MODULE.PLAN_RESTRICTION, MODULE.FeatureUnavailable),
            ("403", "Resource not accessible", MODULE.EvidenceError),
            ("401", MODULE.PLAN_RESTRICTION, MODULE.EvidenceError),
        ):
            result = mock.Mock(returncode=1, stdout=json.dumps({"message": message}), stderr=status)
            with mock.patch.object(MODULE.subprocess, "run", return_value=result):
                with self.assertRaises(expected):
                    MODULE.api("repos/owner/repo/rules/branches/main")

    def test_credential_transport_refuses_external_pagination(self):
        response = io.BytesIO(b"[]")
        response.headers = {"Link": '<https://evil.example/steal>; rel="next"'}
        helper = mock.Mock(returncode=0, stdout="password=test-token\n")
        opener = mock.Mock()
        opener.open.return_value = response
        with mock.patch.object(MODULE.subprocess, "run", return_value=helper), \
             mock.patch.object(MODULE, "build_opener", return_value=opener):
            with self.assertRaisesRegex(MODULE.EvidenceError, "pagination URL"):
                MODULE.credential_api("repos/owner/repo/rules/branches/main", paginate=True)
        self.assertEqual(opener.open.call_count, 1)

    def test_credential_transport_refuses_redirects(self):
        with self.assertRaisesRegex(MODULE.EvidenceError, "redirect refused"):
            MODULE.NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.example")


if __name__ == "__main__":
    unittest.main()
