"""`con_foundation` is a DAO like any other: it runs the source that the DAO factory deploys."""

from __future__ import annotations

import ast
from pathlib import Path

FACTORY = "con_dao_factory.s.py"
FOUNDATION = "con_foundation.s.py"


def foundation_source(contracts_dir: Path) -> str:
    tree = ast.parse((contracts_dir / FACTORY).read_text(encoding="utf-8"))
    [source] = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "DAO_SOURCE"
    ]
    return source
