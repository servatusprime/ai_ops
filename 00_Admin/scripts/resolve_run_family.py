#!/usr/bin/env python3
"""Resolve one run-family route into an exact lock and minimal context pack."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from validate_run_family_graph import (
    ContractError,
    canonical_bytes,
    canonical_content_sha256,
    digest,
    load_yaml,
    validate_graph,
)


def write_yaml(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(value, sort_keys=False, allow_unicode=False),
        encoding="utf-8",
    )


def resolve(
    graph: dict[str, Any],
    *,
    root_id: str,
    variant: str,
    run_instance_id: str,
    parameters: dict[str, Any] | None = None,
    receipts: list[str] | None = None,
    operator_choices: dict[str, bool] | None = None,
    receipt_references: list[str] | None = None,
    repo_root: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve one explicitly named variant in manifest order."""
    normalized = validate_graph(graph)
    if not isinstance(variant, str) or not variant.strip():
        raise ValueError("an explicit variant is required")
    if not run_instance_id.strip():
        raise ValueError("run_instance_id is required")
    parameters = parameters or {}
    receipts = receipts or []
    operator_choices = operator_choices or {}
    artifacts = {row["artifact_id"]: row for row in normalized["artifacts"]}
    if root_id not in artifacts or artifacts[root_id]["artifact_kind"] != "runprogram":
        raise ValueError("root must identify a known runprogram")
    outgoing: dict[str, list[dict[str, Any]]] = {}
    for edge in normalized["consumes"]:
        outgoing.setdefault(edge["consumer_id"], []).append(edge)

    def included(edge: dict[str, Any]) -> bool:
        condition = edge.get("when")
        if condition:
            if "receipt" in condition:
                return condition["receipt"] in receipts
            if "parameter" in condition:
                key = condition["parameter"]
                if key not in parameters:
                    raise ValueError(f"missing condition parameter: {key}")
                return canonical_bytes(parameters[key]) == canonical_bytes(condition["equals"])
            key = condition["operator_choice"]
            if type(operator_choices.get(key)) is not bool:
                raise ValueError(f"explicit operator choice required: {key}")
            return operator_choices[key]
        if edge.get("optional", False):
            key = f'{edge["consumer_id"]}:{edge["route_order"]}'
            if type(operator_choices.get(key)) is not bool:
                raise ValueError(f"explicit choice required for optional entry: {key}")
            return operator_choices[key]
        return True

    selected_ids = {root_id}
    selected_edges: list[dict[str, Any]] = []
    def visit(consumer: str) -> None:
        for edge in sorted(outgoing.get(consumer, []), key=lambda row: row["route_order"]):
            if not included(edge):
                continue
            selected_edges.append(edge)
            selected_ids.add(edge["provider_id"])
            visit(edge["provider_id"])
    visit(root_id)

    resolved_artifacts = [
        {key: artifacts[name][key] for key in (
            "artifact_id", "artifact_kind", "canonical_home", "artifact_version",
            "interface_version", "content_sha256", "manifest_version", "manifest_sha256"
        ) if key in artifacts[name]}
        for name in sorted(selected_ids)
    ]
    profiles = normalized["parameter_profiles"]
    resolved_edges = []
    for edge in selected_edges:
        profile_key = f'{edge["consumer_id"]}:{edge["parameter_profile"]}'
        if profile_key in profiles:
            binding = profiles[profile_key]
        else:
            reference = edge["parameter_profile"]
            if repo_root is None or "<" in reference or ">" in reference:
                raise ValueError(f"unresolved parameter profile: {profile_key} ({reference})")
            base = repo_root.resolve()
            home = Path(artifacts[edge["consumer_id"]]["canonical_home"]).parent
            candidates = [base / reference, base / home / reference]
            target = next((p.resolve() for p in candidates
                           if p.resolve().is_relative_to(base) and p.is_file()), None)
            if target is None or not target.is_relative_to(base):
                raise ValueError(f"unresolved parameter profile: {profile_key} ({reference})")
            binding = {"path": target.relative_to(base).as_posix(),
                       "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                       "values": load_yaml(target)}
        resolved_edges.append({
            **edge,
            "artifact_version": artifacts[edge["provider_id"]]["artifact_version"],
            "interface_version": artifacts[edge["provider_id"]]["interface_version"],
            "profile_bindings": binding,
        })
    resolved_steps: dict[str, list[dict[str, Any]]] = {}
    for name in sorted(selected_ids):
        artifact = artifacts[name]
        if artifact["artifact_kind"] != "runbook" or artifact.get("manifest_version") != "0.2.0":
            continue
        if repo_root is None:
            raise ValueError(f"live repository required for runbook steps: {name}")
        base = repo_root.resolve()
        home = base / artifact["canonical_home"]
        manifest_path = home if home.name == "manifest.yaml" else home.parent / "manifest.yaml"
        if not manifest_path.resolve().is_relative_to(base):
            raise ValueError(f"manifest escapes repository: {name}")
        manifest = load_yaml(manifest_path)
        if digest(manifest) != artifact.get("manifest_sha256"):
            raise ValueError(f"manifest hash mismatch: {name}")
        rows = []
        for step in sorted(manifest.get("steps", []), key=lambda row: row["route_order"]):
            if not included({"when": step.get("when")}):
                continue
            row = dict(step)
            if step.get("script"):
                row["profile"] = manifest["parameter_profiles"][step["step_id"]]
            rows.append(row)
        resolved_steps[name] = rows
    gates: list[Any] = []
    for edge in resolved_edges:
        gates.extend(gate for gate in edge["gates"] if gate not in gates)
    lock = {
        "lock_version": "0.2.0",
        "authority": "derived_resolution_evidence",
        "run_instance_id": run_instance_id,
        "root_consumer_id": root_id,
        "variant": variant,
        "resolved_artifacts": resolved_artifacts,
        "resolved_edges": resolved_edges,
        "resolved_steps": resolved_steps,
        "parameter_bindings": parameters,
        "receipts": sorted(set(receipts)),
        "operator_choices": operator_choices,
        "gates": gates,
        "receipt_references": receipt_references or [f"evidence/{run_instance_id}/run_receipt.yaml"],
    }
    lock["lock_sha256"] = hashlib.sha256(canonical_bytes(lock)).hexdigest()
    reads = [
        {"path": row["canonical_home"], "artifact_id": row["artifact_id"],
         "content_sha256": row["content_sha256"],
         **({"manifest_sha256": row["manifest_sha256"],
             "manifest_path": (Path(row["canonical_home"]) if Path(row["canonical_home"]).name == "manifest.yaml"
                               else Path(row["canonical_home"]).parent / "manifest.yaml").as_posix()}
            if "manifest_sha256" in row else {})}
        for row in resolved_artifacts
    ]
    context_pack = {
        "context_pack_version": "0.2.0",
        "authority": "derived_non_authoritative",
        "root_consumer_id": root_id,
        "variant": variant,
        "resolution_lock_sha256": lock["lock_sha256"],
        "required_reads": reads,
        "selected_artifact_ids": sorted(selected_ids),
        "resolved_interfaces": {name: artifacts[name]["interface_version"] for name in sorted(selected_ids)},
        "required_gates": gates,
        "source_digest": digest(reads),
    }
    return lock, context_pack


def check_live_lock(lock: dict[str, Any], repo_root: Path) -> None:
    """Rebuild from canonical live manifests and file hashes before accepting a lock."""
    from validate_run_family_graph import discover_manifests, graph_from_manifests
    graph = graph_from_manifests(discover_manifests(repo_root))
    expected, _ = resolve(
        graph, root_id=lock["root_consumer_id"], variant=lock["variant"],
        run_instance_id=lock["run_instance_id"], parameters=lock["parameter_bindings"],
        receipts=lock["receipts"], operator_choices=lock["operator_choices"],
        receipt_references=lock["receipt_references"], repo_root=repo_root,
    )
    if expected != lock:
        raise ValueError("resolution lock differs from live sources or bindings")
    root = repo_root.resolve()
    errors = []
    for artifact in expected["resolved_artifacts"]:
        home = artifact["canonical_home"]
        target = (root / home).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            errors.append(f"canonical_home does not exist or escapes repo root: {home}")
        elif canonical_content_sha256(target, artifact.get("manifest_version", "0.1.0")) != artifact["content_sha256"]:
            errors.append(f"content hash mismatch: {home}")
    if errors:
        raise ContractError(errors)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--check-lock", type=Path)
    parser.add_argument("--variant")
    parser.add_argument("--receipt", action="append", default=[])
    parser.add_argument("--operator-choices", type=Path)
    parser.add_argument("--root-id")
    parser.add_argument("--run-instance-id")
    parser.add_argument("--parameters", type=Path)
    parser.add_argument("--output-lock", type=Path)
    parser.add_argument("--output-context-pack", type=Path)
    parser.add_argument("--receipt-reference", action="append", default=[])
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.check_lock:
        check_live_lock(load_yaml(args.check_lock), args.repo_root)
        print(json.dumps({"result": "pass", "lock": str(args.check_lock)}))
        return 0
    if not all((args.input, args.root_id, args.variant, args.run_instance_id,
                args.output_lock, args.output_context_pack)):
        parser.error("resolution requires input, root-id, variant, run-instance-id and both outputs")
    if (args.output_lock.resolve() == args.output_context_pack.resolve()
            or (args.output_lock.exists() and args.output_context_pack.exists()
                and args.output_lock.samefile(args.output_context_pack))):
        parser.error("lock and context-pack outputs must be distinct files")
    graph = load_yaml(args.input)
    parameters = load_yaml(args.parameters) if args.parameters else {}
    lock, context_pack = resolve(
        graph,
        root_id=args.root_id,
        variant=args.variant,
        receipts=args.receipt,
        operator_choices=load_yaml(args.operator_choices) if args.operator_choices else {},
        run_instance_id=args.run_instance_id,
        parameters=parameters,
        repo_root=args.repo_root,
        receipt_references=args.receipt_reference or None,
    )
    write_yaml(args.output_lock, lock)
    write_yaml(args.output_context_pack, context_pack)
    print(
        json.dumps(
            {
                "result": "pass",
                "lock": str(args.output_lock),
                "context_pack": str(args.output_context_pack),
                "lock_sha256": lock["lock_sha256"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
