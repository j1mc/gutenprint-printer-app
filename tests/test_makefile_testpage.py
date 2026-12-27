#!/usr/bin/env python3
"""Verify that the Makefile generates and installs testpage.pdf cleanly."""

import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]

STUB_CC = """#!/bin/sh
out=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    shift
    out="$1"
  fi
  shift
done
if [ -z "$out" ]; then
  echo "stub cc: missing -o" >&2
  exit 2
fi
printf 'stub binary\\n' > "$out"
"""

STUB_GS_OK = """#!/bin/sh
out=""
src=""
for arg in "$@"; do
  case "$arg" in
    -sOutputFile=*) out="${arg#-sOutputFile=}" ;;
    -*) ;;
    *) src="$arg" ;;
  esac
done
printf '%s\\n' "$@" > "${GS_LOG:?}"
if [ -z "$out" ] || [ ! -s "$src" ]; then
  exit 2
fi
printf '%%PDF-1.4\\n%%%%stub from %s\\n' "$src" > "$out"
"""

STUB_GS_FAIL = """#!/bin/sh
for arg in "$@"; do
  case "$arg" in
    -sOutputFile=*) printf 'partial' > "${arg#-sOutputFile=}" ;;
  esac
done
exit 1
"""

STUB_GS_EMPTY = """#!/bin/sh
for arg in "$@"; do
  case "$arg" in
    -sOutputFile=*) : > "${arg#-sOutputFile=}" ;;
  esac
done
exit 0
"""

STUB_GS_FORBIDDEN = """#!/bin/sh
echo "stub gs: should not have been called" >&2
exit 99
"""

STUB_NOOP = """#!/bin/sh
exit 0
"""


def write_executable(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o755)


def run_make(
    args: list[str],
    cwd: Path,
    env: dict[str, str],
    check: bool = True,
) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["make", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"make {' '.join(args)} failed with {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def stage_tree(work: Path, gs_script: str) -> tuple[Path, Path, dict[str, str]]:
    src = work / "src"
    src.mkdir()
    shutil.copy2(ROOT / "Makefile", src / "Makefile")
    shutil.copy2(ROOT / "testpage.ps", src / "testpage.ps")
    shutil.copy2(ROOT / "gutenprint-printer-app.1", src / "gutenprint-printer-app.1")
    shutil.copy2(
        ROOT / "gutenprint-printer-app.service",
        src / "gutenprint-printer-app.service",
    )
    (src / "gutenprint-printer-app.c").write_text("/* stub */\n")

    bins = work / "bin"
    bins.mkdir()
    write_executable(bins / "cc", STUB_CC)
    write_executable(bins / "gs", gs_script)
    write_executable(bins / "pkg-config", STUB_NOOP)
    write_executable(bins / "cups-config", STUB_NOOP)

    gs_log = work / "gs.args"
    env = os.environ.copy()
    env.pop("SNAP", None)
    env["PATH"] = f"{bins}:{env.get('PATH', '')}"
    env["CC"] = str(bins / "cc")
    env["GS_LOG"] = str(gs_log)
    return src, gs_log, env


class MakefileTestPageTests(unittest.TestCase):
    def test_default_make_install_builds_and_installs_testpage_pdf(self):
        source = (ROOT / "gutenprint-printer-app.c").read_text()
        match = re.search(r'^#define TESTPAGE "([^"]+)"', source, re.MULTILINE)
        self.assertIsNotNone(match)
        expected_name = match.group(1)
        self.assertEqual(expected_name, "testpage.pdf")

        with tempfile.TemporaryDirectory(prefix="gp-make-testpage-") as tmp:
            work = Path(tmp)
            src, gs_log, env = stage_tree(work, STUB_GS_OK)
            dest = work / "dest"

            run_make(["-j2"], cwd=src, env=env)
            built = src / expected_name
            self.assertTrue(built.is_file())
            self.assertTrue(built.read_bytes().startswith(b"%PDF-"))
            self.assertFalse((src / f"{expected_name}.tmp").exists())
            self.assertEqual(
                gs_log.read_text().splitlines(),
                [
                    "-q",
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-dFIXEDMEDIA",
                    "-sPAPERSIZE=letter",
                    "-sDEVICE=pdfwrite",
                    f"-sOutputFile={expected_name}.tmp",
                    "testpage.ps",
                ],
            )

            run_make(["install", f"DESTDIR={dest}", "unitdir="], cwd=src, env=env)
            installed = dest / "usr/share/gutenprint-printer-app" / expected_name
            self.assertTrue(installed.is_file())
            self.assertEqual(installed.read_bytes(), built.read_bytes())
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)
            self.assertFalse(
                (dest / "usr/share/gutenprint-printer-app/testpage.ps").exists()
            )
            self.assertFalse((dest / "usr/bin" / expected_name).exists())

            run_make(["clean"], cwd=src, env=env)
            self.assertFalse(built.exists())
            self.assertFalse((src / "gutenprint-printer-app").exists())
            self.assertTrue((src / "testpage.ps").is_file())

    def test_direct_make_install_generates_testpage_pdf(self):
        with tempfile.TemporaryDirectory(prefix="gp-make-direct-") as tmp:
            work = Path(tmp)
            src, _, env = stage_tree(work, STUB_GS_OK)
            dest = work / "dest"

            run_make(
                ["-j2", "install", f"DESTDIR={dest}", "unitdir="],
                cwd=src,
                env=env,
            )
            installed = dest / "usr/share/gutenprint-printer-app/testpage.pdf"
            self.assertTrue(installed.is_file())
            self.assertTrue(installed.read_bytes().startswith(b"%PDF-"))
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)

    def test_oci_make_install_installs_testpage_pdf(self):
        with tempfile.TemporaryDirectory(prefix="gp-make-oci-") as tmp:
            work = Path(tmp)
            src, _, env = stage_tree(work, STUB_GS_OK)
            dest = work / "dest"

            run_make(["clean"], cwd=src, env=env)
            run_make(["-j2", "VERSION=5.3.6"], cwd=src, env=env)
            run_make(
                [
                    f"DESTDIR={dest}",
                    "VERSION=5.3.6",
                    "cupsserverbin=",
                    "unitdir=",
                    "install",
                ],
                cwd=src,
                env=env,
            )
            installed = dest / "usr/share/gutenprint-printer-app/testpage.pdf"
            self.assertTrue(installed.is_file())
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)
            self.assertFalse(
                (dest / "usr/share/gutenprint-printer-app/testpage.ps").exists()
            )
            self.assertTrue(
                (dest / "usr/lib/gutenprint-printer-app/filter").is_dir()
            )
            self.assertTrue(
                (dest / "usr/lib/gutenprint-printer-app/backend").is_dir()
            )

    def test_failed_or_empty_gs_leaves_no_partial_testpage(self):
        for label, gs_script in (
            ("nonzero", STUB_GS_FAIL),
            ("empty", STUB_GS_EMPTY),
        ):
            with self.subTest(mode=label):
                with tempfile.TemporaryDirectory(prefix="gp-make-fail-") as tmp:
                    work = Path(tmp)
                    src, _, env = stage_tree(work, gs_script)
                    result = run_make(
                        ["testpage.pdf"], cwd=src, env=env, check=False
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((src / "testpage.pdf").exists())
                    self.assertFalse((src / "testpage.pdf.tmp").exists())

    def test_snap_build_skips_testpage_pdf_and_gs(self):
        with tempfile.TemporaryDirectory(prefix="gp-make-snap-") as tmp:
            work = Path(tmp)
            src, _, env = stage_tree(work, STUB_GS_FORBIDDEN)
            dest = work / "dest"

            run_make(["-j2", "SNAP=1"], cwd=src, env=env)
            run_make(
                ["SNAP=1", f"DESTDIR={dest}", "unitdir=", "install"],
                cwd=src,
                env=env,
            )
            self.assertFalse((src / "testpage.pdf").exists())
            self.assertFalse(
                (dest / "usr/share/gutenprint-printer-app/testpage.pdf").exists()
            )
            self.assertFalse(
                (dest / "usr/share/gutenprint-printer-app/testpage.ps").exists()
            )

    def test_non_snap_one_env_still_builds_and_installs_testpage_pdf(self):
        for snap_value in ("/snap/code/123", "0", ""):
            with self.subTest(SNAP=snap_value):
                with tempfile.TemporaryDirectory(prefix="gp-make-envsnap-") as tmp:
                    work = Path(tmp)
                    src, _, env = stage_tree(work, STUB_GS_OK)
                    env["SNAP"] = snap_value
                    dest = work / "dest"

                    run_make(["-j2"], cwd=src, env=env)
                    self.assertTrue((src / "testpage.pdf").is_file())
                    run_make(
                        ["install", f"DESTDIR={dest}", "unitdir="],
                        cwd=src,
                        env=env,
                    )
                    installed = dest / "usr/share/gutenprint-printer-app/testpage.pdf"
                    self.assertTrue(installed.is_file())
                    self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)

    def test_snap_and_rock_recipes_pass_snap_one(self):
        for rel_path in ("snap/snapcraft.yaml", "rockcraft.yaml"):
            with self.subTest(recipe=rel_path):
                data = yaml.safe_load((ROOT / rel_path).read_text())
                part = data["parts"]["gutenprint-printer-app"]
                self.assertIn("SNAP=1", part.get("make-parameters", []))

                make_calls = []
                for raw_line in part["override-build"].splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    tokens = shlex.split(line)
                    if tokens and tokens[0] == "make" and "clean" not in tokens:
                        make_calls.append(tokens)

                self.assertGreaterEqual(len(make_calls), 2)
                self.assertTrue(
                    any("install" not in call for call in make_calls),
                    f"{rel_path}: missing make build call",
                )
                self.assertTrue(
                    any("install" in call for call in make_calls),
                    f"{rel_path}: missing make install call",
                )
                for call in make_calls:
                    self.assertIn(
                        "SNAP=1",
                        call,
                        f"{rel_path}: make invocation missing SNAP=1: {call}",
                    )

    def test_container_build_does_not_install_testpage_twice(self):
        app_bst = (ROOT / "elements/printer-app/application.bst").read_text()
        runtime_bst = (ROOT / "elements/printer-app/runtime-files.bst").read_text()

        self.assertIn("path: testpage.ps", app_bst)
        self.assertNotIn("testpage.ps", runtime_bst)
        self.assertNotIn("testpage.pdf", runtime_bst)


if __name__ == "__main__":
    unittest.main(verbosity=2)
