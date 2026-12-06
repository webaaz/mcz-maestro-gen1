"""La spécification docs/regles_metier.md reste alignée avec les tests.

- chaque règle (RM-xx) cite au moins un test ;
- chaque test cité existe ;
- chaque test du dépôt est cité par au moins une règle.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "regles_metier.md"
TESTS = Path(__file__).resolve().parent
SELF = Path(__file__).name

RULE = re.compile(r"^### (RM-\d+) ", re.M)
REF = re.compile(r"`(test_\w+\.py)::(test_\w+)`")


def _rules() -> dict[str, list[tuple[str, str]]]:
    text = SPEC.read_text(encoding="utf-8")
    heads = list(RULE.finditer(text))
    rules = {}
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[head.end() : end]
        assert "**Étant donné**" in body and "**Quand**" in body and "**Alors**" in body, (
            f"{head.group(1)} : Étant donné / Quand / Alors incomplet"
        )
        rules[head.group(1)] = REF.findall(body)
    return rules


def _existing_tests() -> set[tuple[str, str]]:
    found = set()
    for path in TESTS.glob("test_*.py"):
        if path.name == SELF:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                node.name.startswith("test_")
            ):
                found.add((path.name, node.name))
    return found


def test_rule_ids_are_unique_and_contiguous():
    """Un identifiant ne change jamais : une nouvelle règle prend le numéro
    suivant, même rangée au milieu du document."""
    ids = RULE.findall(SPEC.read_text(encoding="utf-8"))
    assert len(ids) == len(set(ids))
    assert sorted(ids) == [f"RM-{n:02d}" for n in range(1, len(ids) + 1)]


def test_every_rule_has_a_test():
    missing = [rule for rule, refs in _rules().items() if not refs]
    assert not missing, f"Règles sans test : {missing}"


def test_cited_tests_exist():
    existing = _existing_tests()
    unknown = sorted(
        f"{rule} → {f}::{t}"
        for rule, refs in _rules().items()
        for f, t in refs
        if (f, t) not in existing
    )
    assert not unknown, f"Tests cités introuvables : {unknown}"


def test_every_test_belongs_to_a_rule():
    cited = {ref for refs in _rules().values() for ref in refs}
    orphans = sorted(f"{f}::{t}" for f, t in _existing_tests() - cited)
    assert not orphans, f"Tests sans règle métier : {orphans}"
