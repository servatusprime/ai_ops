"""Regression tests for provider-backed publication check resolution."""
from __future__ import annotations

import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
