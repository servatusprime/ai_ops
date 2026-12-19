#!/usr/bin/env python3
"""Validate the ai_ops run-family graph contract without hidden authority."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

EXACT_SEMVER = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
VERSION_CONSTRAINT = re.compile(
    r"^(?:(?:>=|<=|>|<|==|=)?[0-9]+(?:\.[0-9]+){0,2})"
    r"(?:,(?:>=|<=|>|<|==|=)?[0-9]+(?:\.[0-9]+){0,2})*$"
)
INTERFACE_VERSION = re.compile(r"^(0|[1-9][0-9]*)(?:\.(0|[1-9][0-9]*)){0,2}$")
INTERFACE_ARTIFACT_ID = re.compile(r"^[a-z][a-z0-9_.:-]*$")
SHA256 = re.compile(r"^[a-f0-9]{64}$")
REGISTRY_VERSION = "0.2.0"
KINDS = {"runprogram", "runbundle", "runbook"}
DIRECTIONS = {
    ("runprogram", "runbundle"),
    ("runbundle", "runbook"),
}
ARTIFACT_REQUIRED_ORDER = (
    "artifact_id",
    "artifact_kind",
    "canonical_home",
    "artifact_version",
    "interface_version",
    "lifecycle",
    "steward",
    "content_sha256",
)
ARTIFACT_REQUIRED = frozenset(ARTIFACT_REQUIRED_ORDER)
EDGE_REQUIRED = {
    "consumer_id",
    "provider_id",
    "version_constraint",
    "interface_constraint",
    "parameter_profile",
    "route_order",
    "optional",
    "gates",
    "entry_artifacts",
    "exit_artifacts",
    "idempotency",
}
ROOT_ALLOWED = {"schema_version", "artifacts", "consumes", "parameter_profiles"}
ARTIFACT_ALLOWED = set(ARTIFACT_REQUIRED) | {
    "manifest_version",
    "manifest_sha256",
    "promotion_target",
    "promotion_gate",
}
MANIFEST_ALLOWED = {
    "manifest_version",
    *ARTIFACT_REQUIRED,
    "consumes",
    "parameter_profiles",
    "entry_artifacts",
    "exit_artifacts",
    "gates",
    "idempotency",
    "promotion_target",
    "promotion_gate",
    "steps",
    "libraries",
}
MANIFEST_REQUIRED = {
    "manifest_version",
    *ARTIFACT_REQUIRED,
    "consumes",
    "parameter_profiles",
}
EDGE_ALLOWED = set(EDGE_REQUIRED) | {"retry", "when", "summary"}
# Order rules: off unless a governed repository's config or a run names them.
ORDER_RULES = tuple(f"R{number}" for number in range(1, 8))
STEP_REQUIRED = frozenset({"step_id", "route_order", "summary"})
STEP_ALLOWED = STEP_REQUIRED | {"script", "operator_stop", "when", "gates"}
GATE_ENFORCERS = ("step", "receipt", "operator_stop")
SCRIPT_SUFFIXES = (".py", ".ps1", ".sh")
DEFAULT_EXECUTION_PROFILE = "00_Admin/runbooks/run_family_execution_profile.yaml"
RECEIPT_VERSION = "0.1.0"
DERIVED_NON_AUTHORITATIVE = "derived_non_authoritative"
PROVIDER_RECEIPT_REQUIRED = {
    "receipt_version",
    "authority",
    "provider_id",
    "interface_version",
    "entry_artifacts",
    "exit_artifacts",
    "validated_capabilities",
    "known_limits",
    "substantiated_by",
}
PROVIDER_RECEIPT_ALLOWED = set(PROVIDER_RECEIPT_REQUIRED)
PROVIDER_CAPABILITY_ALLOWED = {"capability", "evidence_ref"}
PROVIDER_EVIDENCE_ALLOWED = {"kind", "ref"}
INTAKE_RECEIPT_REQUIRED = {
    "receipt_version",
    "authority",
    "provider_id",
    "source_snapshot",
    "items",
}
INTAKE_RECEIPT_ALLOWED = set(INTAKE_RECEIPT_REQUIRED)
INTAKE_SOURCE_SNAPSHOT_ALLOWED = {"package_sha256", "inventory_ref"}
INTAKE_ITEM_ALLOWED = {"name", "disposition", "provenance", "evidence_ref"}
INTAKE_PROVENANCE_ALLOWED = {"source_path", "content_sha256", "size_bytes"}
ADMISSION_DISPOSITIONS = {
    "admitted",
    "conversion_required",
    "reference_only",
    "quarantine",
    "unsupported",
    "blocked",
}
ADMISSION_EVIDENCE_REQUIRED = {"admitted", "conversion_required"}


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonnegative_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
GRAPH_VERSION = "0.2.0"
CONTROL_AUTHORITY = "authored_control_surface"
EXECUTION_GRAPH_REQUIRED = {
    "graph_version",
    "authority",
    "scope",
    "owner_id",
    "reasoning_owner",
    "nodes",
    "edges",
}
NODE_KINDS = {"deterministic", "agentic", "operator"}
ESCALATE_TARGETS = {"reasoning_owner", "operator"}
CHECKPOINT_POLICIES = {
    "none",
    "before_edge",
    "after_receipt",
    "before_edge_and_after_receipt",
}
EDGE_CONTROL_STRINGS = ("entry_evidence", "exit_evidence", "receipt_contract")
# Runtime allowlists mirror the schemas' additionalProperties: false (parity).
EXECUTION_GRAPH_ALLOWED = EXECUTION_GRAPH_REQUIRED
CRITICAL_EDGE_CONTROLS = (
    "entry_evidence",
    "exit_evidence",
    "receipt_contract",
    "checkpoint",
)
NODE_ALLOWED = {
    "id",
    "kind",
    "interface",
    "determinism",
    "onboarding",
    "handoff",
    "gate",
    "executor_ref",
}
GRAPH_EDGE_ALLOWED = {
    "from",
    "to",
    "condition",
    "entry_evidence",
    "exit_evidence",
    "receipt_contract",
    "checkpoint",
    "critical",
    "loop",
}
RUN_STATE_ALLOWED = {
    "state_version",
    "authority",
    "owner_id",
    "graph_ref",
    "graph_sha256",
    "run_instance_id",
    "status",
    "completed_nodes",
    "loop_counters",
    "current_node",
    "handoff_receipts",
    "updated_at",
}
# Nested allowlists mirror the schemas' nested additionalProperties: false.
NODE_INTERFACE_ALLOWED = {"consumes", "produces", "binding"}
NODE_DETERMINISM_ALLOWED = {"idempotent", "content_hashed"}
NODE_ONBOARDING_ALLOWED = {"required_context_pack"}
NODE_HANDOFF_ALLOWED = {"return_contract", "write_scope"}
EDGE_LOOP_ALLOWED = {"condition", "max_cycles", "on_exceed"}
EDGE_LOOP_ON_EXCEED_ALLOWED = {"escalate_to"}
RUN_STATE_LOOP_COUNTER_ALLOWED = {"edge", "count"}
# Identity/composition authority that MUST stay in manifest.yaml, never the graph.
FORBIDDEN_GRAPH_FIELDS = {
    "artifact_id",
    "canonical_home",
    "consumes",
    "interface_version",
    "steward",
    "lifecycle",
}
RUN_STATE_VERSION = "0.1.0"
RUN_STATE_AUTHORITY = "derived_run_state_non_authoritative"
RUN_STATE_REQUIRED = {
    "state_version",
    "authority",
    "owner_id",
    "graph_ref",
    "graph_sha256",
    "run_instance_id",
    "status",
    "completed_nodes",
    "loop_counters",
}
RUN_STATE_STATUS = {"running", "complete", "escalated", "blocked"}


class ContractError(ValueError):
    """Raised when one or more contract violations are found."""

    def __init__(self, errors: list[str]):
        self.errors = sorted(set(errors))
        super().__init__("; ".join(self.errors))


def load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ContractError([f"{path}: document must be a mapping"])
    return data


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def is_repo_relative(value: str) -> bool:
    normalized = value.replace("\\", "/")
    pure = PurePosixPath(normalized)
    return (
        bool(value)
        and not pure.is_absolute()
        and not re.match(r"^[A-Za-z]:", value)
        and ".." not in pure.parts
    )


def interface_compatible(required: str, provided: str) -> bool:
    """Initial compatibility contract: equal major interface version."""
    return required.split(".", 1)[0] == provided.split(".", 1)[0]


def version_tuple(value: str) -> tuple[int, int, int]:
    core = value.split("-", 1)[0].split("+", 1)[0]
    parts = [int(part) for part in core.split(".")]
    return tuple((parts + [0, 0, 0])[:3])


def version_satisfies(constraint: str, provided: str) -> bool:
    candidate = version_tuple(provided)
    operations = {
        ">=": lambda left, right: left >= right,
        "<=": lambda left, right: left <= right,
        ">": lambda left, right: left > right,
        "<": lambda left, right: left < right,
        "==": lambda left, right: left == right,
        "=": lambda left, right: left == right,
        "": lambda left, right: left == right,
    }
    for term in constraint.split(","):
        match = re.fullmatch(
            r"(>=|<=|>|<|==|=)?([0-9]+(?:\.[0-9]+){0,2})", term
        )
        if not match:
            return False
        operator, expected = match.groups()
        if not operations[operator or ""](candidate, version_tuple(expected)):
            return False
    return True


def has_hidden_parent_default(artifact: dict[str, Any]) -> bool:
    home = str(artifact.get("canonical_home", "")).replace("\\", "/").lower()
    kind = artifact.get("artifact_kind")
    if kind == "runbundle":
        return "/run_program_" in f"/{home}" or "/runprogram_" in f"/{home}"
    if kind == "runbook":
        return "/rnb_" in f"/{home}" or "/runbundle" in f"/{home}"
    return False


def has_noncanonical_module_runbook_home(artifact: dict[str, Any]) -> bool:
    """Reject the retired module runbooks path as a parallel discovery home."""
    home = str(artifact.get("canonical_home", "")).replace("\\", "/")
    parts = home.split("/")
    return (
        artifact.get("artifact_kind") == "runbook"
        and len(parts) >= 4
        and parts[0] == "02_Modules"
        and parts[2] == "runbooks"
    )


def affected_consumer_closure(
    graph: dict[str, Any], changed_provider_ids: set[str]
) -> set[str]:
    reverse: dict[str, set[str]] = {}
    for edge in graph["consumes"]:
        reverse.setdefault(edge["provider_id"], set()).add(edge["consumer_id"])
    affected: set[str] = set()
    queue = sorted(changed_provider_ids)
    while queue:
        provider = queue.pop(0)
        for consumer in sorted(reverse.get(provider, set())):
            if consumer not in affected:
                affected.add(consumer)
                queue.append(consumer)
    return affected


def canonical_content_sha256(path: Path, manifest_version: str = "0.2.0") -> str:
    """Hash Markdown with LF line endings; preserve all other bytes."""
    data = path.read_bytes()
    if manifest_version == "0.2.0" and path.suffix.lower() == ".md":
        data = data.replace(bytes((13, 10)), bytes((10,)))
    return hashlib.sha256(data).hexdigest()


def validate_affected_consumer_dispositions(
    graph: dict[str, Any],
    receipt: dict[str, Any],
    changed_provider_ids: set[str],
) -> None:
    if not changed_provider_ids:
        raise ContractError(["at least one --changed-provider is required"])
    expected = affected_consumer_closure(graph, changed_provider_ids)
    actual = {
        row.get("consumer_id")
        for row in receipt.get("affected_consumers", [])
        if row.get("disposition")
        in {"validated", "operator_approved_exception", "not_affected"}
    }
    missing = sorted(expected - actual)
    if missing:
        raise ContractError([
            "missing affected-consumer disposition: " + ", ".join(missing)
        ])


def validate_provider_receipt(receipt: dict[str, Any]) -> None:
    """Reject a malformed or incomplete provider suitability receipt.

    The receipt is optional (see spec_run_family_composition Provider Suitability
    Receipt); enforcement applies only when one is supplied. It is derived
    evidence and never mints identity or redefines an interface.
    """
    errors: list[str] = []
    unsupported = sorted(set(receipt) - PROVIDER_RECEIPT_ALLOWED)
    if unsupported:
        errors.append(
            "provider receipt has unsupported fields: " + ", ".join(unsupported)
        )
    missing = sorted(PROVIDER_RECEIPT_REQUIRED - receipt.keys())
    if missing:
        errors.append("provider receipt missing fields: " + ", ".join(missing))
    if "receipt_version" in receipt and (
        not isinstance(receipt["receipt_version"], str)
        or receipt["receipt_version"] != RECEIPT_VERSION
    ):
        errors.append(f"provider receipt_version must be {RECEIPT_VERSION}")
    if "authority" in receipt and (
        not isinstance(receipt["authority"], str)
        or receipt["authority"] != DERIVED_NON_AUTHORITATIVE
    ):
        errors.append(
            f"provider receipt authority must be {DERIVED_NON_AUTHORITATIVE}"
        )
    interface = receipt.get("interface_version")
    if interface is not None and not (
        isinstance(interface, str) and INTERFACE_VERSION.fullmatch(interface)
    ):
        errors.append("provider receipt interface_version is invalid")
    if "provider_id" in receipt and (
        not isinstance(receipt["provider_id"], str) or not receipt["provider_id"].strip()
    ):
        errors.append("provider receipt provider_id must be a non-empty string")
    for field in ("entry_artifacts", "exit_artifacts", "known_limits"):
        value = receipt.get(field)
        if value is not None and (
            not isinstance(value, list)
            or any(not isinstance(item, str) or not item.strip() for item in value)
        ):
            errors.append(f"provider receipt {field} must be a string array")
    exits = receipt.get("exit_artifacts")
    if isinstance(exits, list) and not exits:
        errors.append("provider receipt exit_artifacts is empty")
    capabilities = receipt.get("validated_capabilities")
    if isinstance(capabilities, list):
        if not capabilities:
            errors.append("provider receipt validated_capabilities is empty")
        for index, cap in enumerate(capabilities):
            if isinstance(cap, dict):
                unsupported_cap = sorted(set(cap) - PROVIDER_CAPABILITY_ALLOWED)
                if unsupported_cap:
                    errors.append(
                        f"provider receipt capability[{index}] has unsupported "
                        "fields: " + ", ".join(unsupported_cap)
                    )
            if (
                not isinstance(cap, dict)
                or not _nonempty_string(cap.get("capability"))
                or not _nonempty_string(cap.get("evidence_ref"))
            ):
                errors.append(
                    f"provider receipt capability[{index}] needs "
                    "capability and evidence_ref"
                )
    elif "validated_capabilities" not in missing:
        errors.append("provider receipt validated_capabilities must be a list")
    substantiated = receipt.get("substantiated_by")
    if isinstance(substantiated, dict):
        unsupported_evidence = sorted(
            set(substantiated) - PROVIDER_EVIDENCE_ALLOWED
        )
        if unsupported_evidence:
            errors.append(
                "provider receipt substantiated_by has unsupported fields: "
                + ", ".join(unsupported_evidence)
            )
        if substantiated.get("kind") not in {
            "run_instance_lock",
            "run_receipt",
        } or not _nonempty_string(substantiated.get("ref")):
            errors.append(
                "provider receipt substantiated_by needs kind "
                "(run_instance_lock|run_receipt) and ref"
            )
    elif "substantiated_by" not in missing:
        errors.append("provider receipt substantiated_by must be an object")
    if errors:
        raise ContractError(errors)


def validate_intake_receipt(receipt: dict[str, Any]) -> None:
    """Reject an intake/admission receipt with missing provenance, incomplete
    dispositions, or unsupported admission evidence.

    Enforces the "nothing disappears silently" rule: every received item must
    carry exactly one disposition plus provenance, and admitted or converted
    items must cite admission evidence.
    """
    errors: list[str] = []
    unsupported = sorted(set(receipt) - INTAKE_RECEIPT_ALLOWED)
    if unsupported:
        errors.append(
            "intake receipt has unsupported fields: " + ", ".join(unsupported)
        )
    missing = sorted(INTAKE_RECEIPT_REQUIRED - receipt.keys())
    if missing:
        errors.append("intake receipt missing fields: " + ", ".join(missing))
    if "receipt_version" in receipt and (
        not isinstance(receipt["receipt_version"], str)
        or receipt["receipt_version"] != RECEIPT_VERSION
    ):
        errors.append(f"intake receipt_version must be {RECEIPT_VERSION}")
    if "authority" in receipt and (
        not isinstance(receipt["authority"], str)
        or receipt["authority"] != DERIVED_NON_AUTHORITATIVE
    ):
        errors.append(
            f"intake receipt authority must be {DERIVED_NON_AUTHORITATIVE}"
        )
    if "provider_id" in receipt and not _nonempty_string(receipt["provider_id"]):
        errors.append("intake receipt provider_id must be a non-empty string")
    snapshot = receipt.get("source_snapshot")
    if isinstance(snapshot, dict):
        unsupported_snapshot = sorted(
            set(snapshot) - INTAKE_SOURCE_SNAPSHOT_ALLOWED
        )
        if unsupported_snapshot:
            errors.append(
                "intake receipt source_snapshot has unsupported fields: "
                + ", ".join(unsupported_snapshot)
            )
        package = snapshot.get("package_sha256")
        if not isinstance(package, str) or not SHA256.fullmatch(package):
            errors.append("intake receipt source_snapshot.package_sha256 is invalid")
        if not _nonempty_string(snapshot.get("inventory_ref")):
            errors.append("intake receipt source_snapshot.inventory_ref is required")
    elif "source_snapshot" not in missing:
        errors.append("intake receipt source_snapshot must be an object")
    items = receipt.get("items")
    if isinstance(items, list):
        if not items:
            errors.append("intake receipt items is empty")
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"intake item [{index}] must be an object")
                continue
            label = item.get("name") if _nonempty_string(item.get("name")) else f"[{index}]"
            if not _nonempty_string(item.get("name")):
                errors.append(f"intake item {label} name must be a non-empty string")
            unsupported_item = sorted(set(item) - INTAKE_ITEM_ALLOWED)
            if unsupported_item:
                errors.append(
                    f"intake item {label} has unsupported fields: "
                    + ", ".join(unsupported_item)
                )
            disposition = item.get("disposition")
            if disposition not in ADMISSION_DISPOSITIONS:
                errors.append(
                    f"intake item {label} disposition must be one of "
                    + ", ".join(sorted(ADMISSION_DISPOSITIONS))
                )
            provenance = item.get("provenance")
            if not isinstance(provenance, dict):
                errors.append(f"intake item {label} missing provenance")
            else:
                unsupported_provenance = sorted(
                    set(provenance) - INTAKE_PROVENANCE_ALLOWED
                )
                if unsupported_provenance:
                    errors.append(
                        f"intake item {label} provenance has unsupported fields: "
                        + ", ".join(unsupported_provenance)
                    )
                content_hash = provenance.get("content_sha256")
                if not isinstance(content_hash, str) or not SHA256.fullmatch(
                    content_hash
                ):
                    errors.append(
                        f"intake item {label} provenance.content_sha256 is invalid"
                    )
                if not _nonempty_string(provenance.get("source_path")):
                    errors.append(
                        f"intake item {label} provenance.source_path is required"
                    )
                if not _nonnegative_integer(provenance.get("size_bytes")):
                    errors.append(
                        f"intake item {label} provenance.size_bytes must be a non-negative integer"
                    )
            if "evidence_ref" in item and not _nonempty_string(
                item.get("evidence_ref")
            ):
                errors.append(
                    f"intake item {label} evidence_ref must be a non-empty string"
                )
            elif disposition in ADMISSION_EVIDENCE_REQUIRED and not _nonempty_string(
                item.get("evidence_ref")
            ):
                errors.append(
                    f"intake item {label} disposition '{disposition}' "
                    "requires evidence_ref"
                )
    elif "items" not in missing:
        errors.append("intake receipt items must be a list")
    if errors:
        raise ContractError(errors)


def _reject_unsupported(
    obj: Any, allowed: set[str], label: str, errors: list[str]
) -> None:
    """Runtime mirror of a schema's `additionalProperties: false` for a mapping."""
    if isinstance(obj, dict):
        extra = obj.keys() - allowed
        if extra:
            errors.append(
                f"{label} has unsupported fields: " + ", ".join(sorted(extra))
            )


def _has_cycle(adjacency: dict[str, list[str]]) -> bool:
    """Detect a cycle in a directed graph via DFS coloring."""
    white, gray, black = 0, 1, 2
    color: dict[str, int] = {}

    def visit(node: str) -> bool:
        color[node] = gray
        for nxt in adjacency.get(node, []):
            state = color.get(nxt, white)
            if state == gray:
                return True
            if state == white and visit(nxt):
                return True
        color[node] = black
        return False

    return any(
        color.get(node, white) == white and visit(node)
        for node in list(adjacency)
    )


def validate_execution_graph(graph: dict[str, Any]) -> None:
    """Reject a malformed run-family execution control graph.

    See spec_execution_control_graph.md. The graph is an authored control
    surface (gates/loops/handoffs); it MUST NOT carry identity or composition
    authority, every loop MUST be bounded and escalate upward, and only
    explicitly declared loop edges may form a cycle.
    """
    errors: list[str] = []
    missing = sorted(EXECUTION_GRAPH_REQUIRED - graph.keys())
    if missing:
        errors.append("execution graph missing fields: " + ", ".join(missing))
    if graph.get("graph_version") not in (None, "0.1.0", GRAPH_VERSION):
        errors.append("execution graph_version must be 0.1.0 or 0.2.0")
    if "authority" in graph and graph["authority"] != CONTROL_AUTHORITY:
        errors.append(f"execution graph authority must be {CONTROL_AUTHORITY}")
    if "scope" in graph and graph["scope"] not in {"runprogram", "runbundle"}:
        errors.append("execution graph scope must be runprogram or runbundle")
    for field in ("owner_id", "reasoning_owner"):
        if field not in missing and not graph.get(field):
            errors.append(f"execution graph {field} must be a non-empty string")
    leaked_top = FORBIDDEN_GRAPH_FIELDS & graph.keys()
    if leaked_top:
        errors.append(
            "execution graph must not carry composition/identity fields: "
            + ", ".join(sorted(leaked_top))
        )
    unsupported_top = graph.keys() - EXECUTION_GRAPH_ALLOWED
    if unsupported_top:
        errors.append(
            "execution graph has unsupported fields: "
            + ", ".join(sorted(unsupported_top))
        )

    node_ids: set[str] = set()
    nodes = graph.get("nodes")
    if isinstance(nodes, list):
        if not nodes:
            errors.append("execution graph has no nodes")
        for index, node in enumerate(nodes):
            if not isinstance(node, dict):
                errors.append(f"execution node [{index}] must be an object")
                continue
            label = node.get("id") or f"[{index}]"
            node_id = node.get("id")
            if node_id:
                if node_id in node_ids:
                    errors.append(f"execution node id is duplicated: {node_id}")
                node_ids.add(node_id)
            kind = node.get("kind")
            if kind not in NODE_KINDS:
                errors.append(
                    f"execution node {label} kind must be one of "
                    + ", ".join(sorted(NODE_KINDS))
                )
            interface = node.get("interface")
            if (
                not isinstance(interface, dict)
                or interface.get("binding") != "resolved_per_run"
            ):
                errors.append(
                    f"execution node {label} interface.binding must be "
                    "resolved_per_run"
                )
            leaked = FORBIDDEN_GRAPH_FIELDS & node.keys()
            if leaked:
                errors.append(
                    f"execution node {label} must not carry composition/identity "
                    "fields: " + ", ".join(sorted(leaked))
                )
            node_extra = node.keys() - NODE_ALLOWED
            if node_extra:
                errors.append(
                    f"execution node {label} has unsupported fields: "
                    + ", ".join(sorted(node_extra))
                )
            _reject_unsupported(
                node.get("interface"), NODE_INTERFACE_ALLOWED,
                f"execution node {label} interface", errors,
            )
            _reject_unsupported(
                node.get("determinism"), NODE_DETERMINISM_ALLOWED,
                f"execution node {label} determinism", errors,
            )
            _reject_unsupported(
                node.get("onboarding"), NODE_ONBOARDING_ALLOWED,
                f"execution node {label} onboarding", errors,
            )
            _reject_unsupported(
                node.get("handoff"), NODE_HANDOFF_ALLOWED,
                f"execution node {label} handoff", errors,
            )
            if kind == "agentic":
                pack = (node.get("onboarding") or {}).get("required_context_pack")
                if not isinstance(pack, list) or not pack:
                    errors.append(
                        f"execution node {label} (agentic) needs a non-empty "
                        "onboarding.required_context_pack"
                    )
                if not node.get("gate"):
                    errors.append(
                        f"execution node {label} (agentic) must declare a gate"
                    )
                handoff = node.get("handoff") or {}
                if not handoff.get("return_contract"):
                    errors.append(
                        f"execution node {label} (agentic) must declare "
                        "handoff.return_contract (evidence/receipt to return)"
                    )
                if not handoff.get("write_scope"):
                    errors.append(
                        f"execution node {label} (agentic) must declare "
                        "handoff.write_scope (permission envelope)"
                    )
            if kind == "deterministic":
                det = node.get("determinism") or {}
                if det.get("idempotent") is not True or det.get(
                    "content_hashed"
                ) is not True:
                    errors.append(
                        f"execution node {label} (deterministic) must declare "
                        "idempotent and content_hashed true"
                    )
    elif "nodes" not in missing:
        errors.append("execution graph nodes must be a list")

    edges = graph.get("edges")
    plain_adjacency: dict[str, list[str]] = {}
    if isinstance(edges, list):
        for index, edge in enumerate(edges):
            if not isinstance(edge, dict):
                errors.append(f"execution edge [{index}] must be an object")
                continue
            src = edge.get("from")
            dst = edge.get("to")
            for endpoint in (src, dst):
                if not _nonempty_string(endpoint):
                    errors.append(f"execution edge [{index}] requires nonempty from and to node IDs")
                elif endpoint not in node_ids:
                    errors.append(
                        f"execution edge references unknown node id: {endpoint}"
                    )
            if not edge.get("condition"):
                errors.append(f"execution edge {src}->{dst} needs a condition")
            edge_extra = edge.keys() - GRAPH_EDGE_ALLOWED
            if edge_extra:
                errors.append(
                    f"execution edge {src}->{dst} has unsupported fields: "
                    + ", ".join(sorted(edge_extra))
                )
            checkpoint = edge.get("checkpoint")
            if checkpoint is not None and checkpoint not in CHECKPOINT_POLICIES:
                errors.append(
                    f"execution edge {src}->{dst} checkpoint must be one of "
                    + ", ".join(sorted(CHECKPOINT_POLICIES))
                )
            for field in EDGE_CONTROL_STRINGS:
                value = edge.get(field)
                if value is not None and (
                    not isinstance(value, str) or not value.strip()
                ):
                    errors.append(
                        f"execution edge {src}->{dst} {field} must be a "
                        "non-empty string"
                    )
            if "critical" in edge and not isinstance(edge["critical"], bool):
                errors.append(
                    f"execution edge {src}->{dst} critical must be a boolean"
                )
            if edge.get("critical") is True:
                missing_controls = [
                    control
                    for control in CRITICAL_EDGE_CONTROLS
                    if not edge.get(control)
                ]
                if missing_controls:
                    errors.append(
                        f"execution edge {src}->{dst} is critical (fail-closed) "
                        "and must declare: " + ", ".join(missing_controls)
                    )
            loop = edge.get("loop")
            if loop is None:
                if _nonempty_string(src) and _nonempty_string(dst):
                    plain_adjacency.setdefault(src, []).append(dst)
            elif not isinstance(loop, dict):
                errors.append(f"execution edge {src}->{dst} loop must be an object")
            else:
                _reject_unsupported(
                    loop, EDGE_LOOP_ALLOWED,
                    f"execution edge {src}->{dst} loop", errors,
                )
                _reject_unsupported(
                    loop.get("on_exceed"), EDGE_LOOP_ON_EXCEED_ALLOWED,
                    f"execution edge {src}->{dst} loop.on_exceed", errors,
                )
                cycles = loop.get("max_cycles")
                if not isinstance(cycles, int) or isinstance(cycles, bool) or cycles < 1:
                    errors.append(f"execution loop {src}->{dst} needs max_cycles >= 1")
                escalate = (loop.get("on_exceed") or {}).get("escalate_to")
                if escalate not in ESCALATE_TARGETS:
                    errors.append(
                        f"execution loop {src}->{dst} on_exceed.escalate_to must be "
                        "reasoning_owner or operator"
                    )
    elif "edges" not in missing:
        errors.append("execution graph edges must be a list")

    if _has_cycle(plain_adjacency):
        errors.append(
            "execution graph has an undeclared cycle (only explicit loop edges "
            "may cycle)"
        )

    if errors:
        raise ContractError(errors)


def validate_execution_graph_run_state(
    state: dict[str, Any], graph: dict[str, Any] | None = None
) -> None:
    """Reject a malformed run-instance execution state for a control graph.

    The run state makes graph execution resumable for a CSCC agent: it freezes
    the graph hash and records progress (current/completed nodes, loop counters,
    handoff receipts). When the graph definition is supplied, the state is
    cross-checked against it (hash match, node membership, loop bounds).
    """
    errors: list[str] = []
    missing = sorted(RUN_STATE_REQUIRED - state.keys())
    if missing:
        errors.append(
            "execution graph run-state missing fields: " + ", ".join(missing)
        )
    if "owner_id" not in missing and not state.get("owner_id"):
        errors.append("execution graph run-state owner_id must be a non-empty string")
    state_extra = state.keys() - RUN_STATE_ALLOWED
    if state_extra:
        errors.append(
            "execution graph run-state has unsupported fields: "
            + ", ".join(sorted(state_extra))
        )
    if state.get("state_version") not in (None, RUN_STATE_VERSION):
        errors.append(f"execution graph run-state state_version must be {RUN_STATE_VERSION}")
    if "authority" in state and state["authority"] != RUN_STATE_AUTHORITY:
        errors.append(
            f"execution graph run-state authority must be {RUN_STATE_AUTHORITY}"
        )
    graph_hash = state.get("graph_sha256")
    if not isinstance(graph_hash, str) or not SHA256.fullmatch(graph_hash):
        errors.append("execution graph run-state graph_sha256 is invalid")
    status = state.get("status")
    if status not in RUN_STATE_STATUS:
        errors.append(
            "execution graph run-state status must be one of "
            + ", ".join(sorted(RUN_STATE_STATUS))
        )
    if status == "running" and not state.get("current_node"):
        errors.append(
            "execution graph run-state with status running needs current_node"
        )
    completed = state.get("completed_nodes")
    if completed is not None and not isinstance(completed, list):
        errors.append("execution graph run-state completed_nodes must be a list")
        completed = None
    loop_counts: dict[str, int] = {}
    counters = state.get("loop_counters")
    if counters is not None:
        if not isinstance(counters, list):
            errors.append("execution graph run-state loop_counters must be a list")
        else:
            for i, counter in enumerate(counters):
                _reject_unsupported(
                    counter, RUN_STATE_LOOP_COUNTER_ALLOWED,
                    f"execution graph run-state loop_counter[{i}]", errors,
                )
                count = counter.get("count") if isinstance(counter, dict) else None
                if (
                    not isinstance(counter, dict)
                    or not counter.get("edge")
                    or not isinstance(count, int)
                    or isinstance(count, bool)
                    or count < 0
                ):
                    errors.append(
                        f"execution graph run-state loop_counter[{i}] needs edge "
                        "and count >= 0"
                    )
                else:
                    loop_counts[counter["edge"]] = count
    receipts = state.get("handoff_receipts")
    if receipts is not None:
        if not isinstance(receipts, list):
            errors.append(
                "execution graph run-state handoff_receipts must be a list"
            )
        elif any(not isinstance(item, str) or not item.strip() for item in receipts):
            errors.append(
                "execution graph run-state handoff_receipts must be non-empty "
                "strings"
            )

    if isinstance(graph, dict):
        if (
            isinstance(graph_hash, str)
            and SHA256.fullmatch(graph_hash)
            and graph_hash != digest(graph)
        ):
            errors.append(
                "execution graph run-state graph_sha256 does not match the "
                "supplied graph"
            )
        if (
            state.get("owner_id")
            and graph.get("owner_id")
            and state["owner_id"] != graph["owner_id"]
        ):
            errors.append(
                f"execution graph run-state owner_id '{state['owner_id']}' does "
                f"not match graph owner_id '{graph['owner_id']}'"
            )
        node_ids = {
            node.get("id")
            for node in graph.get("nodes", [])
            if isinstance(node, dict)
        }
        current = state.get("current_node")
        if current and current not in node_ids:
            errors.append(
                f"execution graph run-state current_node is not a graph node: {current}"
            )
        for done in completed or []:
            if done not in node_ids:
                errors.append(
                    f"execution graph run-state completed node not in graph: {done}"
                )
        loop_bounds: dict[str, Any] = {}
        for edge in graph.get("edges", []):
            if isinstance(edge, dict) and isinstance(edge.get("loop"), dict):
                loop_bounds[f"{edge.get('from')}->{edge.get('to')}"] = edge[
                    "loop"
                ].get("max_cycles")
        for edge_key, count in loop_counts.items():
            if edge_key not in loop_bounds:
                errors.append(
                    "execution graph run-state loop_counter references a non-loop "
                    f"edge: {edge_key}"
                )
            elif isinstance(loop_bounds[edge_key], int) and count > loop_bounds[edge_key]:
                errors.append(
                    f"execution graph run-state loop {edge_key} exceeded max_cycles "
                    f"({count} > {loop_bounds[edge_key]})"
                )

    if errors:
        raise ContractError(errors)


def validate_registry_readme_parity(
    registry: dict[str, Any], readme_text: str
) -> None:
    missing = sorted(
        row["artifact_id"]
        for row in registry.get("artifacts", [])
        if row.get("artifact_kind") == "runbook"
        and row["artifact_id"] not in readme_text
    )
    if missing:
        raise ContractError([
            "README/registry parity missing runbooks: " + ", ".join(missing)
        ])


def graph_from_manifests(paths: list[Path]) -> dict[str, Any]:
    artifacts: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    parameter_profiles: dict[str, Any] = {}
    for path in sorted(paths, key=lambda item: item.as_posix()):
        manifest = load_yaml(path)
        unsupported = sorted(set(manifest) - MANIFEST_ALLOWED)
        if unsupported:
            raise ContractError(
                [
                    f"{path}: unsupported manifest fields: "
                    + ", ".join(unsupported)
                ]
            )
        missing = sorted(MANIFEST_REQUIRED - manifest.keys())
        if missing:
            raise ContractError(
                [f"{path}: missing manifest fields: " + ", ".join(missing)]
            )
        if manifest.get("manifest_version") not in ("0.1.0", "0.2.0"):
            raise ContractError([f"{path}: manifest_version must be 0.1.0 or 0.2.0"])
        consumes = manifest.get("consumes")
        if not isinstance(consumes, list):
            raise ContractError([f"{path}: manifest consumes must be a list"])
        for index, edge in enumerate(consumes):
            if not isinstance(edge, dict):
                raise ContractError(
                    [f"{path}: manifest consumes[{index}] must be a mapping"]
                )
        profiles = manifest.get("parameter_profiles")
        if not isinstance(profiles, dict):
            raise ContractError(
                [f"{path}: manifest parameter_profiles must be a mapping"]
            )
        for name, profile in profiles.items():
            if not isinstance(name, str) or not name:
                raise ContractError(
                    [f"{path}: manifest parameter profile names must be non-empty strings"]
                )
            if not isinstance(profile, dict):
                raise ContractError(
                    [f"{path}: manifest parameter profile {name} must be a mapping"]
                )
        if "entry_artifacts" in manifest:
            entry_artifacts = manifest["entry_artifacts"]
            if (
                not isinstance(entry_artifacts, list)
                or any(not isinstance(value, str) for value in entry_artifacts)
            ):
                raise ContractError(
                    [
                        f"{path}: manifest entry_artifacts must be a string array"
                    ]
                )
            node_interface_entries = [
                value
                for value in entry_artifacts
                if INTERFACE_ARTIFACT_ID.fullmatch(value)
            ]
            if (
                len(node_interface_entries) == len(entry_artifacts)
                and len(entry_artifacts) != len(set(entry_artifacts))
            ):
                raise ContractError(
                    [
                        f"{path}: manifest entry_artifacts must contain unique "
                        "node-interface ids"
                    ]
                )
        for field in ("promotion_target", "promotion_gate"):
            if field in manifest and (
                not isinstance(manifest[field], str) or not manifest[field].strip()
            ):
                raise ContractError(
                    [f"{path}: manifest {field} must be a non-empty string"]
                )
        artifact = {
            key: manifest.get(key)
            for key in (*ARTIFACT_REQUIRED_ORDER, "promotion_target", "promotion_gate")
            if key in manifest
        }
        if manifest["manifest_version"] == "0.2.0":
            artifact["manifest_version"] = "0.2.0"
            artifact["manifest_sha256"] = digest(manifest)
        artifacts.append(artifact)
        consumer_id = manifest.get("artifact_id")
        for edge in consumes:
            copied = dict(edge)
            copied["_declared_by"] = consumer_id
            edges.append(copied)
        for name, profile in profiles.items():
            profile_key = f"{consumer_id}:{name}"
            parameter_profiles[profile_key] = profile
    return {
        "schema_version": "0.1.0",
        "artifacts": artifacts,
        "consumes": edges,
        "parameter_profiles": parameter_profiles,
    }


def discover_manifests(repo_root: Path) -> list[Path]:
    """Discover authoritative run-family manifests at approved canonical homes."""
    patterns = (
        "00_Admin/runbooks/**/manifest.yaml",
        "02_Modules/**/docs/runbooks/**/manifest.yaml",
    )
    found: set[Path] = set()
    for pattern in patterns:
        found.update(path for path in repo_root.glob(pattern) if path.is_file())
    return sorted(found, key=lambda path: path.as_posix())


def _execution_graph_sets(
    home: Path,
) -> tuple[dict[str, set[str]], dict[str, list[str]]]:
    """Return producers and consumers without treating self-production as closure."""

    graph_path = home / "execution_graph.yaml"
    if not graph_path.is_file():
        return {}, {}
    graph = load_yaml(graph_path)
    produced_by: dict[str, set[str]] = {}
    consumed_by: dict[str, list[str]] = {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id", "?"))
        interface = node.get("interface") or {}
        outputs = interface.get("produces") or []
        inputs = interface.get("consumes") or []
        if isinstance(outputs, list):
            for value in outputs:
                if isinstance(value, str):
                    produced_by.setdefault(value, set()).add(node_id)
        if isinstance(inputs, list):
            for value in inputs:
                if isinstance(value, str):
                    consumed_by.setdefault(value, []).append(node_id)
    return produced_by, consumed_by


def validate_graph_artifact_closure(
    repo_root: Path,
    manifests: list[Path] | None = None,
    artifact_ids: set[str] | None = None,
) -> list[str]:
    """Return unsatisfied interface inputs for discovered run-family artifacts."""

    repo_root = repo_root.resolve()
    manifests = manifests if manifests is not None else discover_manifests(repo_root)
    records: dict[str, tuple[Path, dict[str, Any]]] = {}
    findings: list[str] = []
    for path in manifests:
        manifest = load_yaml(path)
        artifact_id = manifest.get("artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id:
            continue
        if artifact_id in records:
            findings.append(
                f"duplicate manifest artifact_id discovered: {artifact_id}"
            )
            continue
        records[artifact_id] = (path.parent, manifest)

    selected = set(artifact_ids or records)
    for artifact_id in sorted(selected):
        record = records.get(artifact_id)
        if record is None:
            continue
        home, manifest = record
        produced_by, consumed_by = _execution_graph_sets(home)
        if not consumed_by:
            continue
        entry_artifacts = {
            value
            for value in manifest.get("entry_artifacts") or []
            if isinstance(value, str) and INTERFACE_ARTIFACT_ID.fullmatch(value)
        }
        composed_outputs: set[str] = set()
        for edge in manifest.get("consumes") or []:
            if not isinstance(edge, dict):
                continue
            provider = records.get(edge.get("provider_id"))
            if provider is not None:
                provider_produced, _ = _execution_graph_sets(provider[0])
                composed_outputs.update(provider_produced)
        for value, nodes in sorted(consumed_by.items()):
            producers = produced_by.get(value, set())
            if any(producer != node for producer in producers for node in nodes):
                continue
            if value in entry_artifacts or value in composed_outputs:
                continue
            findings.append(
                f"{artifact_id}: '{value}' consumed by {', '.join(nodes)} "
                "but produced by nothing and not declared external"
            )
    return findings


def validate_graph(
    document: dict[str, Any],
    *,
    repo_root: Path | None = None,
    check_files: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    unsupported_root = sorted(set(document) - ROOT_ALLOWED)
    if unsupported_root:
        errors.append(
            "unsupported top-level fields: " + ", ".join(unsupported_root)
        )
    if "consumed_by" in document:
        errors.append("top-level consumed_by is prohibited manual reverse authority")
    artifacts_raw = document.get("artifacts")
    edges_raw = document.get("consumes")
    if not isinstance(artifacts_raw, list):
        raise ContractError(["artifacts must be an array"])
    if not isinstance(edges_raw, list):
        raise ContractError(["consumes must be an array"])

    by_id: dict[str, dict[str, Any]] = {}
    by_home: dict[str, str] = {}
    by_hash: dict[str, str] = {}
    for index, artifact in enumerate(artifacts_raw):
        label = f"artifacts[{index}]"
        if not isinstance(artifact, dict):
            errors.append(f"{label} must be a mapping")
            continue
        missing = sorted(ARTIFACT_REQUIRED - artifact.keys())
        if missing:
            errors.append(f"{label} missing fields: {', '.join(missing)}")
        unsupported = sorted(set(artifact) - ARTIFACT_ALLOWED)
        if unsupported:
            errors.append(f"{label} unsupported fields: {', '.join(unsupported)}")
        if "consumed_by" in artifact:
            errors.append(f"{label} contains prohibited consumed_by")
        if artifact.get("manifest_version", "0.1.0") not in ("0.1.0", "0.2.0"):
            errors.append(f"{label}.manifest_version is invalid")
        if artifact.get("manifest_version") == "0.2.0" and not (
            isinstance(artifact.get("manifest_sha256"), str)
            and SHA256.fullmatch(artifact["manifest_sha256"])
        ):
            errors.append(f"{label}.manifest_sha256 is required for version 0.2.0")
        artifact_id = artifact.get("artifact_id")
        kind = artifact.get("artifact_kind")
        home = artifact.get("canonical_home")
        version = artifact.get("artifact_version")
        interface = artifact.get("interface_version")
        content_hash = artifact.get("content_sha256")
        if not isinstance(artifact_id, str) or not artifact_id:
            errors.append(f"{label}.artifact_id must be non-empty")
        elif artifact_id in by_id:
            errors.append(f"duplicate artifact_id: {artifact_id}")
        else:
            by_id[artifact_id] = artifact
        if kind not in KINDS:
            errors.append(f"{label}.artifact_kind is invalid: {kind}")
        if has_hidden_parent_default(artifact):
            errors.append(f"{label} contains hidden parent default: {home}")
        if has_noncanonical_module_runbook_home(artifact):
            errors.append(f"{label} uses retired module runbooks home: {home}")
        if not isinstance(home, str) or not is_repo_relative(home):
            errors.append(f"{label}.canonical_home must be repo-relative")
        elif home in by_home and by_home[home] != artifact_id:
            errors.append(f"duplicate canonical_home: {home}")
        else:
            by_home[home] = str(artifact_id)
        if not isinstance(version, str) or not EXACT_SEMVER.fullmatch(version):
            errors.append(f"{label}.artifact_version must be exact semver")
        if not isinstance(interface, str) or not INTERFACE_VERSION.fullmatch(interface):
            errors.append(f"{label}.interface_version is invalid")
        if not isinstance(content_hash, str) or not SHA256.fullmatch(content_hash):
            errors.append(f"{label}.content_sha256 is invalid")
        elif content_hash in by_hash and by_hash[content_hash] != artifact_id:
            errors.append(
                "copied implementation hash shared by "
                f"{by_hash[content_hash]} and {artifact_id}"
            )
        else:
            by_hash[content_hash] = str(artifact_id)
        for field in ("promotion_target", "promotion_gate"):
            if field in artifact and (
                not isinstance(artifact[field], str) or not artifact[field].strip()
            ):
                errors.append(f"{label}.{field} must be a non-empty string")
        if check_files and repo_root is not None and isinstance(home, str):
            target = (repo_root / home).resolve()
            try:
                target.relative_to(repo_root.resolve())
            except ValueError:
                errors.append(f"{label}.canonical_home escapes repo root")
            else:
                if not target.is_file():
                    errors.append(f"canonical_home does not exist: {home}")
                elif isinstance(content_hash, str):
                    actual = canonical_content_sha256(target, artifact.get("manifest_version", "0.1.0"))
                    if actual != content_hash:
                        errors.append(f"content hash mismatch: {home}")

    adjacency: dict[str, list[str]] = {artifact_id: [] for artifact_id in by_id}
    route_orders: dict[str, set[int]] = {}
    clean_edges: list[dict[str, Any]] = []
    for index, edge in enumerate(edges_raw):
        label = f"consumes[{index}]"
        if not isinstance(edge, dict):
            errors.append(f"{label} must be a mapping")
            continue
        public_edge = {k: v for k, v in edge.items() if not k.startswith("_")}
        missing = sorted(EDGE_REQUIRED - public_edge.keys())
        if missing:
            errors.append(f"{label} missing fields: {', '.join(missing)}")
        unsupported = sorted(set(public_edge) - EDGE_ALLOWED)
        if unsupported:
            errors.append(f"{label} unsupported fields: {', '.join(unsupported)}")
        consumer_id = public_edge.get("consumer_id")
        provider_id = public_edge.get("provider_id")
        declared_by = edge.get("_declared_by")
        if declared_by is not None and declared_by != consumer_id:
            errors.append(
                f"{label} is declared by {declared_by}, not consumer {consumer_id}"
            )
        consumer = by_id.get(consumer_id)
        provider = by_id.get(provider_id)
        if consumer is None:
            errors.append(f"{label} unresolved consumer_id: {consumer_id}")
        if provider is None:
            errors.append(f"{label} unresolved provider_id: {provider_id}")
        if consumer_id == provider_id:
            errors.append(f"{label} self-consumption is prohibited")
        if consumer and provider:
            direction = (
                consumer.get("artifact_kind"),
                provider.get("artifact_kind"),
            )
            if direction not in DIRECTIONS:
                errors.append(
                    f"{label} illegal direction: {direction[0]}->{direction[1]}"
                )
            version = public_edge.get("version_constraint")
            if not isinstance(version, str) or not VERSION_CONSTRAINT.fullmatch(version):
                errors.append(f"{label}.version_constraint is invalid")
            elif not version_satisfies(
                version, str(provider.get("artifact_version", ""))
            ):
                errors.append(
                    f"{label} version constraint not satisfied by provider {provider_id}"
                )
            interface = public_edge.get("interface_constraint")
            if not isinstance(interface, str) or not INTERFACE_VERSION.fullmatch(interface):
                errors.append(f"{label}.interface_constraint is invalid")
            elif not interface_compatible(
                interface, str(provider.get("interface_version", ""))
            ):
                errors.append(
                    f"{label} incompatible interface for provider {provider_id}"
                )
            adjacency.setdefault(str(consumer_id), []).append(str(provider_id))
        route_order = public_edge.get("route_order")
        if not isinstance(route_order, int) or isinstance(route_order, bool) or route_order < 0:
            errors.append(f"{label}.route_order must be a non-negative integer")
        elif isinstance(consumer_id, str):
            used = route_orders.setdefault(consumer_id, set())
            if route_order in used:
                errors.append(
                    f"duplicate route_order {route_order} for {consumer_id}"
                )
            used.add(route_order)
        if not isinstance(public_edge.get("optional"), bool):
            errors.append(f"{label}.optional must be boolean")
        gates = public_edge.get("gates")
        if (
            not isinstance(gates, list)
            or not all(_gate_shape_ok(value) for value in gates)
            or any(value in gates[:position] for position, value in enumerate(gates))
        ):
            errors.append(f"{label}.gates must be unique gate strings or gate mappings")
        for field in ("entry_artifacts", "exit_artifacts"):
            values = public_edge.get(field)
            if (
                not isinstance(values, list)
                or any(not isinstance(value, str) or not value for value in values)
                or len(values) != len(set(values))
            ):
                errors.append(f"{label}.{field} must be a unique string array")
        idempotency = public_edge.get("idempotency")
        if not isinstance(idempotency, dict):
            errors.append(f"{label}.idempotency must be a mapping")
        else:
            keys = idempotency.get("key_fields")
            if (
                not isinstance(keys, list)
                or not keys
                or any(not isinstance(value, str) or not value for value in keys)
                or len(keys) != len(set(keys))
            ):
                errors.append(
                    f"{label}.idempotency.key_fields must be a non-empty unique string array"
                )
            if not isinstance(idempotency.get("replay_safe"), bool):
                errors.append(f"{label}.idempotency.replay_safe must be boolean")
        clean_edges.append(public_edge)

    state: dict[str, int] = {}

    def visit(node: str, trail: list[str]) -> None:
        if state.get(node) == 1:
            errors.append(f"consumption cycle: {' -> '.join(trail + [node])}")
            return
        if state.get(node) == 2:
            return
        state[node] = 1
        for provider in sorted(adjacency.get(node, [])):
            visit(provider, trail + [node])
        state[node] = 2

    for artifact_id in sorted(by_id):
        visit(artifact_id, [])
    if errors:
        raise ContractError(errors)
    return {
        "artifacts": sorted(by_id.values(), key=lambda row: row["artifact_id"]),
        "consumes": sorted(
            clean_edges,
            key=lambda row: (
                row["consumer_id"],
                row["route_order"],
                row["provider_id"],
            ),
        ),
        "parameter_profiles": document.get("parameter_profiles", {}),
    }


CHILD_KIND = {"runprogram": "runbundle", "runbundle": "runbook"}


def validate_containment(
    graph: dict[str, Any], exempt: set[str] | None = None
) -> list[str]:
    """Return one finding per run-family parent with no child of the next kind.

    A runprogram consumes at least one runbundle and a runbundle at least one
    runbook (``spec_run_family_composition.md``). ``exempt`` is a dated
    baseline kept in the governed repo's config; an exemption that names an
    unknown artifact or one that now has a child is reported as stale so a
    baseline cannot outlive its cause.
    """

    exempt = exempt or set()
    by_id = {row["artifact_id"]: row for row in graph["artifacts"]}
    has_child: set[str] = set()
    for edge in graph["consumes"]:
        consumer = by_id.get(edge["consumer_id"])
        provider = by_id.get(edge["provider_id"])
        if (
            consumer
            and provider
            and CHILD_KIND.get(consumer["artifact_kind"]) == provider["artifact_kind"]
        ):
            has_child.add(consumer["artifact_id"])
    findings: list[str] = []
    for artifact_id, row in sorted(by_id.items()):
        child = CHILD_KIND.get(row["artifact_kind"])
        if child and artifact_id not in has_child and artifact_id not in exempt:
            findings.append(f"{artifact_id}: {row['artifact_kind']} consumes no {child}")
    for artifact_id in sorted(exempt):
        row = by_id.get(artifact_id)
        if row is None or artifact_id in has_child or row["artifact_kind"] not in CHILD_KIND:
            findings.append(f"{artifact_id}: stale containment exemption")
    return findings


def _gate_shape_ok(value: Any) -> bool:
    """A gate is a label, or a mapping that names what enforces it."""
    if isinstance(value, str):
        return bool(value)
    if not isinstance(value, dict) or set(value) != {"gate", "enforced_by"}:
        return False
    enforced_by = value["enforced_by"]
    return (
        _nonempty_string(value["gate"])
        and isinstance(enforced_by, dict)
        and len(enforced_by) == 1
        and next(iter(enforced_by)) in GATE_ENFORCERS
        and _nonempty_string(next(iter(enforced_by.values())))
    )


def _when_ok(value: Any) -> bool:
    """One of three forms: receipt present, parameter equals, operator chooses."""
    if not isinstance(value, dict):
        return False
    if set(value) in ({"receipt"}, {"operator_choice"}):
        return _nonempty_string(next(iter(value.values())))
    return (
        set(value) == {"parameter", "equals"}
        and _nonempty_string(value["parameter"])
        and value["equals"] is not None
    )


def manifests_by_id(paths: list[Path]) -> dict[str, tuple[Path, dict[str, Any]]]:
    loaded = ((path, load_yaml(path)) for path in paths)
    return {str(manifest.get("artifact_id")): (path, manifest) for path, manifest in loaded}


def _dict_rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _row_order(row: dict[str, Any]) -> int:
    value = row.get("route_order")
    return value if _nonnegative_integer(value) else 0


def _conditions(marker: str, row: dict[str, Any]) -> frozenset[str]:
    """What must be true for this edge or step to run at all."""
    found = {repr(sorted(row["when"].items()))} if _when_ok(row.get("when")) else set()
    if row.get("optional") is True:
        found.add(f"optional:{marker}")
    return frozenset(found)


def _artifact_names(edge: dict[str, Any], key: str) -> set[str]:
    """Names a receipt reference may use: the listed entry or its file stem."""
    names: set[str] = set()
    for value in edge.get(key) or []:
        text = str(value)
        names |= {text, text.rsplit("/", 1)[-1].rsplit(".", 1)[0].strip("{}")}
    return names


def _composition(
    root: str,
    manifests: dict[str, tuple[Path, dict[str, Any]]],
    steps: dict[str, list[dict[str, Any]]],
) -> tuple[list[tuple[str, str, bool, frozenset[str]]], list[tuple]]:
    """Flatten one root into its steps in run order, and the gates met on the way."""
    ran: list[tuple[str, str, bool, frozenset[str]]] = []  # runbook, step, is_stop, conditions
    uses: list[tuple] = []  # owner, gate, own runbook, last usable step, conditions, receipts

    def use(owner, gates, local, limit, conditions, receipts):
        uses.extend(
            (owner, gate, local, limit, conditions, receipts)
            for gate in gates or []
            if isinstance(gate, dict) and _gate_shape_ok(gate)
        )

    def entry_limit(start: int) -> int:
        """An entry gate may be enforced by the first step of what it opens."""
        return start if len(ran) > start else start - 1

    def walk(artifact_id, trail, conditions, receipts):
        manifest = manifests[artifact_id][1]
        local = artifact_id if manifest.get("artifact_kind") == "runbook" else None
        edges = sorted(_dict_rows(manifest.get("consumes")), key=_row_order)
        entry, handed, inputs = len(ran), set(receipts), set(receipts)
        for edge in edges:
            inputs |= _artifact_names(edge, "entry_artifacts")
            child = str(edge.get("provider_id"))
            if child not in manifests or child in trail:
                continue
            inner = conditions | _conditions(f"{artifact_id}>{child}:{_row_order(edge)}", edge)
            scope = handed | _artifact_names(edge, "entry_artifacts")
            start = len(ran)
            walk(child, trail | {child}, inner, scope)
            own = child if child in steps else None
            use(f"{artifact_id} -> {child}", edge.get("gates"), own, entry_limit(start), inner, scope)
            if inner == conditions:
                handed |= _artifact_names(edge, "exit_artifacts")
        for step in sorted(steps.get(artifact_id, []), key=_row_order):
            step_id = str(step.get("step_id"))
            inner = conditions | _conditions(f"{artifact_id}.{step_id}", step)
            ran.append((artifact_id, step_id, bool(step.get("operator_stop")), inner))
            use(f"{artifact_id}.{step_id}", step.get("gates"), artifact_id, len(ran) - 1, inner, receipts)
        use(artifact_id, manifest.get("gates"), local, entry_limit(entry), conditions, inputs)

    walk(root, {root}, frozenset(), set())
    return ran, uses


def _gate_reach_findings(
    manifests: dict[str, tuple[Path, dict[str, Any]]],
    steps: dict[str, list[dict[str, Any]]],
) -> list[str]:
    """Each gate's enforcer runs before what it gates, wherever that is composed."""
    consumed = {
        str(edge.get("provider_id"))
        for _, manifest in manifests.values()
        for edge in _dict_rows(manifest.get("consumes"))
    }
    findings: list[str] = []
    for root in sorted(set(manifests) - consumed):
        ran, uses = _composition(root, manifests, steps)
        for owner, gate, local, limit, conditions, receipts in uses:
            kind, target = next(iter(gate["enforced_by"].items()))
            if kind == "receipt":
                if target not in receipts:
                    findings.append(f"R2: {owner}: under {root}, no listed artifact is the receipt: {target}")
                continue
            runbook, _, step_id = target.rpartition(".")
            runbook = runbook or local
            if not any(
                (name, step) == (runbook, step_id) and (is_stop or kind == "step") and needs <= conditions
                for name, step, is_stop, needs in ran[: limit + 1]
            ):
                hint = "" if runbook else " (write <runbook_id>.<step_id>)"
                findings.append(f"R2: {owner}: under {root}, gate is not enforced before it: {target}{hint}")
    return findings


def _runbook_profile_findings(artifact_id: str, manifest: dict[str, Any]) -> list[str]:
    """Check version 0.2 runbook profiles against their authored steps."""
    if manifest.get("manifest_version") != "0.2.0" or manifest.get("artifact_kind") != "runbook":
        return []
    profiles = manifest.get("parameter_profiles")
    if not isinstance(profiles, dict):
        return [f"R2: {artifact_id}: runbook parameter_profiles must be a mapping"]
    scripted = {
        str(step.get("step_id")): step for step in _dict_rows(manifest.get("steps"))
        if step.get("script")
    }
    findings = []
    if set(profiles) != set(scripted):
        findings.append(f"R2: {artifact_id}: profiles must match scripted step IDs exactly")
    for step_id, step in scripted.items():
        profile = profiles.get(step_id)
        if not isinstance(profile, dict):
            findings.append(f"R2: {artifact_id}.{step_id}: missing step profile")
            continue
        argv = profile.get("argv")
        script = str(step["script"])
        targets = {script, "repo:" + script}
        valid_argv = (
            isinstance(argv, list) and bool(argv)
            and all(isinstance(arg, str) for arg in argv)
            and (argv[0] in targets or (
                len(argv) >= 2 and (
                    argv[0] in {"python", "python3"}
                    or re.fullmatch(r"\{(?:[A-Za-z_][A-Za-z0-9_]*_)?python\}", argv[0])
                ) and argv[1] in targets
            ))
        )
        if not valid_argv:
            findings.append(f"R2: {artifact_id}.{step_id}: argv must execute its declared script")
        if set(profile) - {"argv", "mode", "note"} or any(
            not isinstance(profile[key], str) for key in ("mode", "note") if key in profile
        ):
            findings.append(f"R2: {artifact_id}.{step_id}: invalid step profile fields")
    return findings


README_HEADINGS = {
    "runprogram": ("Purpose", "Scope", "Runbundles", "Execution Strategy", "Sequence and Naming",
                   "Authority Source", "CSCC Preflight", "Status", "Maintenance", "Axis Mapping", "References"),
    "runbundle": ("Purpose", "Scope", "Contents", "Execution Strategy", "Sequence and Naming",
                  "Authority Source", "CSCC Preflight", "Status", "Maintenance", "Axis Mapping", "References"),
}


def _readme_order_findings(repo_root: Path, artifact_id: str, manifest: dict[str, Any]) -> list[str]:
    kind = manifest.get("artifact_kind")
    if kind not in README_HEADINGS:
        return []
    home = repo_root / str(manifest.get("canonical_home", ""))
    if not is_repo_relative(str(manifest.get("canonical_home", ""))) or not home.is_file():
        return [f"R4: {artifact_id}: README does not resolve"]
    text = home.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+?)\s*$", text, re.MULTILINE)
    findings = [f"R4: {artifact_id}: missing README heading {heading}"
                for heading in README_HEADINGS[kind] if heading not in headings]
    for heading in ("Execution Log", "Selfcheck Results", "Crosscheck Stop Marker"):
        if heading in headings:
            findings.append(f"R4: {artifact_id}: run record {heading} belongs in run logs")
    sections = re.split(r"(?m)^## ", text)
    for section in sections:
        heading = section.splitlines()[0] if section.splitlines() else ""
        lines = section.splitlines()
        separator = re.compile(r"\s*\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)+\s*\|?\s*")
        tables = [line for line, following in zip(lines, lines[1:], strict=False)
                  if "|" in line and separator.fullmatch(following)]
        for header in tables:
            order_section = heading in {"Runbundles", "Contents", "Sequence and Naming", "Sequence",
                                        "Execution Order", "Ordered Execution Queue"}
            order_header = re.search(r"\b(?:runbundle|runbook|step|sequence|execution order|run order)\b",
                                     header, re.IGNORECASE)
            if order_section or order_header:
                findings.append(f"R4: {artifact_id}: replace the hand-kept order table with the generated map")
                break
    return findings


def _control_order_findings(path: Path, artifact_id: str, manifest: dict[str, Any]) -> list[str]:
    graph_path = path.parent / "execution_graph.yaml"
    if not graph_path.is_file():
        return []
    graph = load_yaml(graph_path)
    validate_execution_graph(graph)
    findings = []
    if graph.get("owner_id") != artifact_id:
        findings.append(f"R6: {artifact_id}: control graph owner differs")
    entries = sorted(_dict_rows(manifest.get("consumes")), key=_row_order)
    providers = [row["provider_id"] for row in entries]
    nodes = _dict_rows(graph.get("nodes"))
    adjacency: dict[str, set[str]] = {}
    for edge in _dict_rows(graph.get("edges")):
        if not edge.get("loop"):
            adjacency.setdefault(str(edge["from"]), set()).add(str(edge["to"]))
    def reaches(start: str, target: str) -> bool:
        pending, seen = list(adjacency.get(start, ())), set()
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current not in seen:
                seen.add(current)
                pending.extend(adjacency.get(current, ()))
        return False
    bound = [(str(node["id"]), node.get("executor_ref")) for node in nodes
             if node.get("executor_ref") in providers]
    for index, (node_id, _) in enumerate(bound):
        for other_id, _ in bound[index + 1:]:
            if not reaches(node_id, other_id) and not reaches(other_id, node_id):
                findings.append(f"R6: {artifact_id}: ambiguous control order for {node_id} and {other_id}")
    ordered = sorted(bound, key=lambda row: sum(
        reaches(other_id, row[0]) for other_id, _ in bound if other_id != row[0]))
    if [ref for _, ref in ordered] != providers:
        findings.append(f"R6: {artifact_id}: control order disagrees with manifest")
        return findings
    node_ids = {str(node["id"]) for node in nodes}
    incoming = {target for targets in adjacency.values() for target in targets}
    roots = node_ids - incoming
    terminals = {node for node in node_ids if not adjacency.get(node)}
    all_edges: dict[str, set[str]] = {}
    for edge in _dict_rows(graph.get("edges")):
        all_edges.setdefault(str(edge["from"]), set()).add(str(edge["to"]))
    def reachable_without(excluded: str) -> set[str]:
        pending, seen = list(roots - {excluded}), set()
        while pending:
            node = pending.pop()
            if node == excluded or node in seen:
                continue
            seen.add(node)
            pending.extend(all_edges.get(node, ()))
        return seen
    for (node_id, provider), entry in zip(ordered, entries, strict=False):
        if entry.get("optional") or entry.get("when"):
            continue
        if terminals & reachable_without(node_id):
            findings.append(f"R6: {artifact_id}: control path bypasses required {provider}")
    return findings


def order_rule_findings(
    repo_root: Path,
    manifest_paths: list[Path],
    rules: set[str],
    execution_profile: Path | None = None,
    registry_owner: str = "shared",
) -> list[str]:
    """Return findings for the enabled order rules."""
    findings: list[str] = []
    manifests = manifests_by_id(manifest_paths)
    steps = {
        artifact_id: _dict_rows(manifest.get("steps"))
        for artifact_id, (_, manifest) in manifests.items()
        if manifest.get("artifact_kind") == "runbook"
    }
    step_scripts = {
        str(step["script"]) for rows in steps.values() for step in rows if step.get("script")
    }
    libraries = {
        str(value)
        for _, manifest in manifests.values()
        if manifest.get("artifact_kind") == "runbook"
        for value in manifest.get("libraries") or []
    }

    if "R1" in rules:
        parents: dict[str, set[str]] = {}
        for artifact_id, (_, manifest) in manifests.items():
            for edge in _dict_rows(manifest.get("consumes")):
                parents.setdefault(str(edge.get("provider_id")), set()).add(artifact_id)
        for artifact_id, (path, manifest) in sorted(manifests.items()):
            if len(parents.get(artifact_id, ())) < 2:
                continue
            text = path.read_text(encoding="utf-8")
            home = repo_root / str(manifest.get("canonical_home"))
            if home.is_file() and home.resolve() != path.resolve():
                text += "\n" + home.read_text(encoding="utf-8")
            ancestors: set[str] = set()
            pending = list(parents[artifact_id])
            while pending:
                name = pending.pop()
                if name not in ancestors:
                    ancestors.add(name)
                    pending.extend(parents.get(name, ()))
            findings.extend(
                f"R1: {artifact_id}: shared artifact names its consumer {name}"
                for name in sorted(ancestors)
                if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
            )

    if "R2" in rules:
        step_ids: set[str] = set()
        stop_ids: set[str] = set()
        for runbook_id, rows in steps.items():
            for step in rows:
                names = {str(step.get("step_id")), f"{runbook_id}.{step.get('step_id')}"}
                step_ids |= names
                if step.get("operator_stop"):
                    stop_ids |= names
        gates: list[tuple[str, Any]] = []
        for artifact_id, (_, manifest) in sorted(manifests.items()):
            findings.extend(_runbook_profile_findings(artifact_id, manifest))
            gates.extend((artifact_id, gate) for gate in manifest.get("gates") or [])
            providers: dict[str, list[dict[str, Any]]] = {}
            for edge in _dict_rows(manifest.get("consumes")):
                providers.setdefault(str(edge.get("provider_id")), []).append(edge)
                gates.extend((artifact_id, gate) for gate in edge.get("gates") or [])
                if "when" in edge and not _when_ok(edge["when"]):
                    child = edge.get("provider_id")
                    findings.append(f"R2: {artifact_id}: `when` on {child} is not one of the three forms")
            for provider_id, edges in providers.items():
                if len(edges) > 1 and not all(_nonempty_string(edge.get("summary")) for edge in edges):
                    findings.append(f"R2: {artifact_id}: repeated entry {provider_id} needs a summary saying why")
        for artifact_id, rows in sorted(steps.items()):
            declared = manifests[artifact_id][1].get("steps")
            if declared is not None and (not isinstance(declared, list) or len(rows) != len(declared)):
                findings.append(f"R2: {artifact_id}: steps must be a list of mappings")
            seen_ids: set[str] = set()
            seen_orders: set[int] = set()
            for step in rows:
                label = f"R2: {artifact_id}.{step.get('step_id')}"
                missing = sorted(STEP_REQUIRED - step.keys())
                unknown = sorted(set(step) - STEP_ALLOWED)
                if missing or unknown:
                    findings.append(f"{label}: missing {missing} or unsupported {unknown}")
                step_id, order = str(step.get("step_id")), step.get("route_order")
                if step_id in seen_ids:
                    findings.append(f"{label}: duplicate step_id")
                seen_ids.add(step_id)
                if not _nonnegative_integer(order) or order in seen_orders:
                    findings.append(f"{label}: route_order must be a unique non-negative integer")
                else:
                    seen_orders.add(order)
                if bool(step.get("script")) == bool(step.get("operator_stop")):
                    findings.append(f"{label}: needs exactly one of script or operator_stop")
                elif step.get("script") and not (
                    is_repo_relative(str(step["script"])) and (repo_root / str(step["script"])).is_file()
                ):
                    findings.append(f"{label}: script does not resolve: {step['script']}")
                if "when" in step and not _when_ok(step["when"]):
                    findings.append(f"{label}: `when` is not one of the three forms")
                gates.extend((f"{artifact_id}.{step_id}", gate) for gate in step.get("gates") or [])
        for owner, gate in gates:
            if not isinstance(gate, dict) or not _gate_shape_ok(gate):
                findings.append(f"R2: {owner}: gate names nothing that enforces it: {gate}")
                continue
            kind, target = next(iter(gate["enforced_by"].items()))
            if kind == "step" and target not in step_ids:
                findings.append(f"R2: {owner}: gate step does not exist: {target}")
            if kind == "operator_stop" and target not in stop_ids:
                findings.append(f"R2: {owner}: gate operator stop does not exist: {target}")
        findings.extend(_gate_reach_findings(manifests, steps))

    checks: dict[str, Any] = {}
    if rules & {"R3", "R7"}:
        profile_path = execution_profile or repo_root / DEFAULT_EXECUTION_PROFILE
        if profile_path.is_file():
            checks = load_yaml(profile_path).get("order_checks") or {}

    if "R3" in rules:
        for artifact_id, (_, manifest) in sorted(manifests.items()):
            if manifest.get("artifact_kind") != "runbook" and ("steps" in manifest or "libraries" in manifest):
                findings.append(f"R3: {artifact_id}: only a Runbook orders scripts")
        patterns = checks.get("runner_profiles")
        if not isinstance(patterns, list):
            findings.append("R3: execution profile declares no order_checks.runner_profiles list")
            patterns = []
        outside = [str(pattern) for pattern in patterns if not is_repo_relative(str(pattern))]
        findings.extend(f"R3: runner profile pattern leaves the repository: {pattern}" for pattern in outside)
        inside = [str(pattern) for pattern in patterns if str(pattern) not in outside]
        for profile in sorted({path for pattern in inside for path in repo_root.glob(pattern)}):
            name = profile.relative_to(repo_root).as_posix()
            document = load_yaml(profile)
            if "steps" in document:
                findings.append(f"R3: {name}: runner profile holds its own step order")
            pending = [document]
            while pending:
                value = pending.pop()
                if isinstance(value, dict):
                    pending.extend(value.values())
                elif isinstance(value, list):
                    pending.extend(value)
                elif isinstance(value, str) and value.endswith(SCRIPT_SUFFIXES):
                    script = value.removeprefix("repo:")
                    if script not in step_scripts | libraries:
                        findings.append(f"R3: {name}: runs an unlisted script: {script}")

    if "R4" in rules:
        for artifact_id, (_, manifest) in sorted(manifests.items()):
            findings.extend(_readme_order_findings(repo_root, artifact_id, manifest))

    if "R6" in rules:
        for artifact_id, (path, manifest) in sorted(manifests.items()):
            findings.extend(_control_order_findings(path, artifact_id, manifest))

    if "R5" in rules:
        import generate_run_family_views as views_module  # deferred: it imports this module

        findings.extend(
            f"R5: generated view is stale: {item}"
            for item in views_module.stale_order_views(
                repo_root, manifest_paths, registry_owner=registry_owner
            )
        )

    if "R7" in rules:
        roots = checks.get("script_roots")
        if not isinstance(roots, list) or not roots:
            findings.append("R7: execution profile declares no order_checks.script_roots")
            roots = []
        excepted: set[str] = set()
        for row in checks.get("script_exceptions") or []:
            path = str(row.get("path", "")) if isinstance(row, dict) else ""
            if not (path and (repo_root / path).is_file() and _nonempty_string(row.get("reason"))):
                findings.append(f"R7: exception needs an existing script and a reason: {row}")
            excepted.add(path)
        covered = step_scripts | libraries | excepted
        for root in roots:
            base = repo_root / str(root)
            if not (is_repo_relative(str(root)) and base.is_dir()):
                findings.append(f"R7: script root does not exist: {root}")
                continue
            for script in sorted(base.rglob("*")):
                if (
                    script.suffix in SCRIPT_SUFFIXES
                    and script.name != "__init__.py"
                    and "__pycache__" not in script.parts
                    and script.relative_to(repo_root).as_posix() not in covered
                ):
                    findings.append(
                        f"R7: {script.relative_to(repo_root).as_posix()}: "
                        "no Runbook step, declared library or recorded exception"
                    )
    return sorted(set(findings))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    # The composition source is optional: receipt and execution-graph
    # validators run standalone. --run-receipt still requires a source.
    source = parser.add_mutually_exclusive_group(required=False)
    source.add_argument("--input", type=Path, help="Aggregate graph YAML")
    source.add_argument(
        "--manifest",
        type=Path,
        action="append",
        help="Consumer manifest; repeat for each manifest",
    )
    source.add_argument(
        "--discover",
        action="store_true",
        help="Discover manifests from approved canonical homes under --repo-root",
    )
    source.add_argument(
        "--check",
        action="store_true",
        help="Run the canonical discovery, file, registry, and README parity checks",
    )
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument(
        "--check-closure",
        action="store_true",
        help="Check executable input closure using canonical manifest discovery",
    )
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--run-receipt", type=Path)
    parser.add_argument("--provider-receipt", type=Path)
    parser.add_argument("--intake-receipt", type=Path)
    parser.add_argument("--execution-graph", type=Path)
    parser.add_argument("--execution-graph-state", type=Path)
    parser.add_argument("--changed-provider", action="append", default=[])
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--runbooks-readme", type=Path)
    parser.add_argument(
        "--check-containment",
        action="store_true",
        help="Report a runprogram with no runbundle or a runbundle with no runbook",
    )
    parser.add_argument(
        "--containment-severity",
        choices=("warning", "error"),
        default="warning",
        help="warning lists findings in the receipt and passes; error fails",
    )
    parser.add_argument(
        "--containment-exempt",
        action="append",
        default=[],
        help="Artifact id baselined from the containment check; repeat per id",
    )
    parser.add_argument(
        "--enable-rules",
        default="",
        help=f"Comma-separated order rules to run: {', '.join(ORDER_RULES)}",
    )
    parser.add_argument(
        "--execution-profile",
        type=Path,
        help="Repository execution profile read by R3 and R7",
    )
    parser.add_argument("--registry-owner", choices=("shared", "local"), default="shared")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    has_source = bool(
        args.input or args.manifest or args.discover or args.check or args.check_closure
    )
    standalone = bool(
        args.provider_receipt
        or args.intake_receipt
        or args.execution_graph
        or args.execution_graph_state
    )
    try:
        if not has_source and not standalone and not args.run_receipt:
            raise ContractError([
                "supply a composition source (--input/--manifest/--discover/"
                "--check) or a standalone --provider-receipt/--intake-receipt/"
                "--execution-graph/--execution-graph-state argument"
            ])
        normalized = None
        manifest_paths: list[Path] | None = None
        if has_source:
            if args.input:
                document = load_yaml(args.input)
            elif args.discover or args.check or args.check_closure:
                manifest_paths = discover_manifests(args.repo_root)
                document = graph_from_manifests(manifest_paths)
            else:
                document = graph_from_manifests(args.manifest)
            normalized = validate_graph(
                document,
                repo_root=args.repo_root,
                check_files=args.check_files or args.check,
            )
        if args.check_closure:
            closure_findings = validate_graph_artifact_closure(
                args.repo_root, manifest_paths or args.manifest
            )
            if closure_findings:
                raise ContractError(closure_findings)
        rules = {value.strip() for value in args.enable_rules.split(",") if value.strip()}
        if rules:
            if rules - set(ORDER_RULES):
                raise ContractError([f"unknown rules: {', '.join(sorted(rules - set(ORDER_RULES)))}"])
            paths = manifest_paths or args.manifest
            if not paths:
                raise ContractError(["--enable-rules requires --manifest, --discover or --check"])
            rule_findings = order_rule_findings(
                args.repo_root, paths, rules, args.execution_profile, args.registry_owner
            )
            if rule_findings:
                raise ContractError(rule_findings)
        containment_findings: list[str] = []
        if args.check_containment:
            if normalized is None:
                raise ContractError([
                    "--check-containment requires a composition source "
                    "(--input/--manifest/--discover/--check)"
                ])
            containment_findings = validate_containment(
                normalized, set(args.containment_exempt)
            )
            if containment_findings and args.containment_severity == "error":
                raise ContractError(containment_findings)
        if args.check:
            args.registry = args.registry or args.repo_root / "00_Admin/runbooks/run_family_registry.yaml"
            args.runbooks_readme = args.runbooks_readme or args.repo_root / "00_Admin/runbooks/README.md"
        if args.run_receipt:
            if normalized is None:
                raise ContractError([
                    "--run-receipt requires a composition source "
                    "(--input/--manifest/--discover/--check)"
                ])
            validate_affected_consumer_dispositions(
                normalized, load_yaml(args.run_receipt), set(args.changed_provider)
            )
        if args.provider_receipt:
            validate_provider_receipt(load_yaml(args.provider_receipt))
        if args.intake_receipt:
            validate_intake_receipt(load_yaml(args.intake_receipt))
        if args.execution_graph:
            validate_execution_graph(load_yaml(args.execution_graph))
        if args.execution_graph_state:
            paired = load_yaml(args.execution_graph) if args.execution_graph else None
            validate_execution_graph_run_state(
                load_yaml(args.execution_graph_state), paired
            )
        if args.registry or args.runbooks_readme:
            if not (args.registry and args.runbooks_readme):
                raise ContractError([
                    "--registry and --runbooks-readme must be supplied together"
                ])
            validate_registry_readme_parity(
                load_yaml(args.registry),
                args.runbooks_readme.read_text(encoding="utf-8"),
            )
        receipt = {
            "validator": "validate_run_family_graph.py",
            "result": "pass",
        }
        if normalized is not None:
            receipt["source_digest"] = digest(normalized)
            receipt["artifact_count"] = len(normalized["artifacts"])
            receipt["edge_count"] = len(normalized["consumes"])
        if containment_findings:
            receipt["warnings"] = containment_findings
        if args.receipt:
            args.receipt.parent.mkdir(parents=True, exist_ok=True)
            args.receipt.write_text(
                json.dumps(receipt, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        print(json.dumps(receipt, sort_keys=True))
        return 0
    except (ContractError, OSError, yaml.YAMLError) as exc:
        errors = exc.errors if isinstance(exc, ContractError) else [str(exc)]
        print(
            json.dumps(
                {
                    "validator": "validate_run_family_graph.py",
                    "result": "fail",
                    "errors": sorted(errors),
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
