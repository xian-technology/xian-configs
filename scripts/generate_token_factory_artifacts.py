#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import difflib
import sys
from pathlib import Path

from xian_compiler_core import compile_contract_artifact

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN_FACTORY_PATH = REPO_ROOT / "contracts" / "token_factory.s.py"
TOKEN_TEMPLATE_PATH = (
    REPO_ROOT / "contracts" / "templates" / "token_factory_xsc001_token_template.s.py"
)
CONTRACT_TEMPLATE_PATH = (
    REPO_ROOT / "contracts" / "templates" / "token_factory_contract_template.s.py"
)
TOKEN_TEMPLATE_MODULE = "__TEMPLATE__"
VM_PROFILE = "xian_vm_v2"
GENERATED_START_MARKER = "# GENERATED TOKEN FACTORY ARTIFACTS START"
GENERATED_END_MARKER = "# GENERATED TOKEN FACTORY ARTIFACTS END"
STRING_CHUNK_SIZE = 88
CONTRACT_TEMPLATE_PLACEHOLDER = "{{ GENERATED_TOKEN_ARTIFACTS }}"


def _chunked_python_string(name: str, value: str) -> str:
    chunks = [
        value[index : index + STRING_CHUNK_SIZE]
        for index in range(0, len(value), STRING_CHUNK_SIZE)
    ] or [""]
    lines = [f"{name} = ("]
    lines.extend(f"    {chunk!r}" for chunk in chunks)
    lines.append(")")
    return "\n".join(lines)


def permit_extension() -> str:
    """Reuse the native permit and its allowance writer without importing currency."""
    currency = REPO_ROOT / "contracts" / "currency.s.py"
    module = ast.parse(currency.read_text(encoding="utf-8"))
    definitions = {}
    for node in module.body:
        if isinstance(node, ast.FunctionDef):
            definitions[node.name] = node
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            definitions[node.targets[0].id] = node
    hooks = TOKEN_TEMPLATE_PATH.with_name("token_factory_permit_hooks.s.py")
    blocks = [hooks.read_text(encoding="utf-8")]
    for name in ("permit_nonces", "set_allowance", "permit"):
        blocks.append(ast.unparse(definitions[name]))
    return "\n\n".join(blocks)


def render_generated_block() -> str:
    source = TOKEN_TEMPLATE_PATH.read_text(encoding="utf-8")
    artifacts = compile_contract_artifact(
        TOKEN_TEMPLATE_MODULE, source, vm_profile=VM_PROFILE
    )

    base = artifacts["source"]
    extended = compile_contract_artifact(
        TOKEN_TEMPLATE_MODULE,
        source + "\n\n" + permit_extension(),
        vm_profile=VM_PROFILE,
    )["source"]
    if not extended.startswith(base):
        raise ValueError("The permit extension changed the base token source.")

    lines = [
        GENERATED_START_MARKER,
        (
            "# Source of truth: "
            "contracts/templates/ and contracts/currency.s.py. "
            "Regenerate via `uv run --project ../xian-cli python "
            "./scripts/generate_token_factory_artifacts.py --write`."
        ),
        _chunked_python_string("XSC001_TOKEN_SOURCE", base),
        _chunked_python_string("XSC002_PERMIT_SOURCE", extended[len(base) :]),
        GENERATED_END_MARKER,
    ]
    return "\n".join(lines)


def render_token_factory_contract() -> str:
    template = CONTRACT_TEMPLATE_PATH.read_text(encoding="utf-8")
    if CONTRACT_TEMPLATE_PLACEHOLDER not in template:
        raise SystemExit(
            "token factory contract template is missing the generated artifacts placeholder"
        )
    return template.replace(
        CONTRACT_TEMPLATE_PLACEHOLDER,
        render_generated_block(),
    )


def verify_token_factory_artifacts() -> None:
    existing = TOKEN_FACTORY_PATH.read_text(encoding="utf-8")
    updated = render_token_factory_contract()
    if updated != existing:
        diff = "".join(
            difflib.unified_diff(
                existing.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=str(TOKEN_FACTORY_PATH),
                tofile=str(TOKEN_FACTORY_PATH),
            )
        )
        raise SystemExit(
            "token_factory generated artifacts are stale; run "
            "`uv run --project ../xian-cli python "
            "./scripts/generate_token_factory_artifacts.py --write`\n" + diff
        )


def write_token_factory_artifacts() -> None:
    TOKEN_FACTORY_PATH.write_text(
        render_token_factory_contract(),
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate the token_factory embedded token source"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if token_factory.s.py is not up to date",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="rewrite token_factory.s.py with the generated artifact block",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        verify_token_factory_artifacts()
        return 0
    if args.write:
        write_token_factory_artifacts()
        return 0
    print("specify --check or --write", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
