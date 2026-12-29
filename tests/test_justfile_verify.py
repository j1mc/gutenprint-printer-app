"""Verify that `just verify` starts with `just validate` without duplicating its checks."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse_recipe_commands(justfile_text: str, recipe: str) -> list[str]:
    """Return the non-empty, non-comment command lines of a Justfile recipe."""
    match = re.search(
        rf"(?m)^{re.escape(recipe)}(?:\s+[^:\n]*)?:[^\n]*\n((?:[ \t]+[^\n]*\n|\n)*)",
        justfile_text,
    )
    if not match:
        raise ValueError(f"Justfile recipe {recipe!r} not found")
    commands = []
    for raw_line in match.group(1).splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        commands.append(line)
    return commands


def verify_contract_errors(justfile_text: str) -> list[str]:
    """Check that `verify` starts with `just validate` and does not repeat `validate` steps."""
    errors = []
    validate_cmds = parse_recipe_commands(justfile_text, "validate")
    verify_cmds = parse_recipe_commands(justfile_text, "verify")

    if not validate_cmds:
        errors.append("validate recipe has no commands")
    if not verify_cmds or verify_cmds[0] != "just validate":
        first = verify_cmds[0] if verify_cmds else "<empty>"
        errors.append(f"verify must start with 'just validate', got {first!r}")

    duplicates = [cmd for cmd in verify_cmds if cmd in set(validate_cmds)]
    if duplicates:
        errors.append(
            "verify duplicates commands already run by validate: "
            + ", ".join(duplicates)
        )
    return errors


class JustfileVerifyContractTests(unittest.TestCase):
    def test_repository_verify_starts_with_validate_without_duplicates(self):
        justfile_text = (ROOT / "Justfile").read_text()
        self.assertEqual(verify_contract_errors(justfile_text), [])

    def test_validate_runs_entrypoint_checks_removed_from_verify(self):
        justfile_text = (ROOT / "Justfile").read_text()
        validate_cmds = parse_recipe_commands(justfile_text, "validate")
        verify_cmds = parse_recipe_commands(justfile_text, "verify")

        for script in ("tests/entrypoint-validation.sh", "tests/entrypoint-supervisor.sh"):
            self.assertIn(script, validate_cmds)
            self.assertNotIn(script, verify_cmds)

        self.assertLess(
            verify_cmds.index("just validate"),
            verify_cmds.index("just build"),
        )

    def test_contract_rejects_missing_or_late_validate_and_duplicates(self):
        missing = "validate:\n    tests/a.sh\n\nverify:\n    just build\n"
        self.assertTrue(verify_contract_errors(missing))

        late = "validate:\n    tests/a.sh\n\nverify:\n    just build\n    just validate\n"
        self.assertTrue(verify_contract_errors(late))

        duplicate = (
            "validate:\n"
            "    tests/entrypoint-validation.sh\n\n"
            "verify:\n"
            "    just validate\n"
            "    tests/entrypoint-validation.sh\n"
            "    just build\n"
        )
        errors = verify_contract_errors(duplicate)
        self.assertEqual(len(errors), 1)
        self.assertIn("tests/entrypoint-validation.sh", errors[0])


if __name__ == "__main__":
    unittest.main()
