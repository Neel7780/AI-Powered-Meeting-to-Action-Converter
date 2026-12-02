"""Run first-order mutations on temporary copies of ActionPulse's scoped utilities."""

import argparse
import ast
import copy
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PYTHON_MODULES = [
    "app/utils/dates.py",
    "app/parsers/__init__.py",
    "app/parsers/clean.py",
    "app/parsers/docx.py",
    "app/parsers/srt.py",
    "app/parsers/text.py",
    "app/parsers/vtt.py",
    "app/services/caption_cleaner.py",
]
PYTHON_TESTS = ["tests/test_dates.py", "tests/test_parsers.py", "tests/test_caption_cleaner.py"]
TS_MODULE = "src/utils/chatHelpers.ts"
TS_TEST = "tests/chatPhase0.test.ts"
OPERATORS = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv, ast.FloorDiv: ast.Mult,
    ast.Div: ast.Mult, ast.Mod: ast.Mult,
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
    ast.In: ast.NotIn, ast.NotIn: ast.In,
    ast.And: ast.Or, ast.Or: ast.And,
}


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    line: int
    column: int
    operator: str
    replacement: str
    invalid: bool = False


def python_edits(source: bytes):
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def edit(node, operator, replacement):
        start = offsets[node.lineno - 1] + node.col_offset
        end = offsets[node.end_lineno - 1] + node.end_col_offset
        column = len(lines[node.lineno - 1][:node.col_offset].decode()) + 1
        return Edit(start, end, node.lineno, column, operator, replacement)

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and type(node.value) is bool:
            yield edit(node, "VAL_BOOL", repr(not node.value))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            yield edit(node, "VAL_NUM", str(node.value + 1))
        elif isinstance(node, ast.If):
            yield edit(node.test, "NEG", f"not ({ast.unparse(node.test)})")
        elif isinstance(node, ast.Compare):
            for index, operator in enumerate(node.ops):
                changed = copy.copy(node)
                changed.ops = node.ops.copy()
                changed.ops[index] = OPERATORS[type(operator)]()
                yield edit(node, "ROR", f"({ast.unparse(changed)})")
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2:
            changed = copy.copy(node)
            changed.op = OPERATORS[type(node.op)]()
            yield edit(node, "LCR", f"({ast.unparse(changed)})")
        elif isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            changed = copy.copy(node)
            changed.op = OPERATORS[type(node.op)]()
            yield edit(node, "AOR", f"({ast.unparse(changed)})")
        elif isinstance(node, ast.AugAssign) and type(node.op) in (ast.Add, ast.Sub):
            changed = copy.copy(node)
            changed.op = OPERATORS[type(node.op)]()
            yield edit(node, "ASR", ast.unparse(changed))
        elif isinstance(node, (ast.Break, ast.Continue)):
            yield edit(node, "SDL", "pass")
        elif isinstance(node, ast.Return) and node.value and ast.unparse(node.value) != "None":
            yield edit(node.value, "RET", "None")


def test_command(stack, node):
    if stack == "backend":
        return [sys.executable, "-B", "-m", "pytest", "-q", "-x", "--tb=line", "-p", "no:cacheprovider", *PYTHON_TESTS]
    return [node, "--test", "--test-isolation=none", "--test-reporter=tap", TS_TEST]


def run_tests(command, cwd, timeout):
    env = {
        key: os.environ[key]
        for key in ("PATH", "LANG", "LC_ALL", "TZ", "SYSTEMROOT")
        if key in os.environ
    }
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHON_DOTENV_DISABLED="1", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", timeout=timeout, check=False,
    )


def snapshot(stack, destination, tests_ref=None):
    if stack == "backend":
        shutil.copytree(ROOT / stack / "app", destination / "app", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / stack / "tests/fixtures", destination / "tests/fixtures")
        tests = PYTHON_TESTS
    else:
        shutil.copytree(ROOT / stack / "src", destination / "src")
        (destination / "tests").mkdir()
        (destination / "package.json").write_text('{"type":"module"}\n')
        tests = [TS_TEST]
    for path in tests:
        if tests_ref:
            content = subprocess.check_output(["git", "show", f"{tests_ref}:{stack}/{path}"], cwd=ROOT)
            (destination / path).write_bytes(content)
        else:
            shutil.copy2(ROOT / stack / path, destination / path)


def classify(stack, result):
    if result.returncode == 0:
        return "survived", ""
    pattern = r"^FAILED (.+)" if stack == "backend" else r"^not ok \d+ - (.+)"
    failure = re.search(pattern, result.stdout, re.MULTILINE)
    if result.returncode == 1 and failure:
        return "killed", failure.group(1)
    import_failure = re.search(r"^E\s+(?:\w+\.)?\w+(?:Error|Exception): .+", result.stdout, re.MULTILINE)
    if stack == "backend" and result.returncode == 2 and import_failure:
        return "crashed", import_failure.group(0)
    return "error", result.stdout[-350:].strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New or empty results directory")
    parser.add_argument("--node", default=shutil.which("node"), help="Node.js 24 executable")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=5, help="Per-mutant limit in seconds")
    parser.add_argument("--tests-ref", help="Use the three backend tests and chat test from this Git revision")
    args = parser.parse_args()
    if not args.node or args.workers < 1 or args.timeout <= 0:
        parser.error("Specify a Node.js executable, positive worker count and positive timeout.")
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error("Use a new or empty output directory.")

    backend = {path: (ROOT / "backend" / path).read_bytes() for path in PYTHON_MODULES}
    frontend = (ROOT / "frontend" / TS_MODULE).read_bytes()
    ts_edits = subprocess.check_output([
        args.node, str(Path(__file__).with_name("typescript_edits.cjs")),
        str(ROOT / "frontend" / TS_MODULE), str(ROOT / "frontend/package.json"),
    ])
    jobs = [
        ("backend", path, source, edit)
        for path, source in backend.items() for edit in python_edits(source)
    ]
    jobs.extend(("frontend", TS_MODULE, frontend, Edit(**entry)) for entry in json.loads(ts_edits))
    state = threading.local()
    baseline = {}

    with tempfile.TemporaryDirectory(prefix="actionpulse-mutations-") as temporary:
        scratch = Path(temporary)
        for stack in ("backend", "frontend"):
            original = scratch / f"original-{stack}"
            snapshot(stack, original, args.tests_ref)
            result = run_tests(test_command(stack, args.node), original, max(30, args.timeout))
            (args.output / f"{stack}-baseline.txt").write_text(result.stdout)
            if result.returncode:
                raise SystemExit(f"{stack} baseline failed. See the output directory.")
            baseline[stack] = original

        def evaluate(job):
            stack, path, source, edit = job
            original = source[edit.start:edit.end].decode()
            mutated = source[:edit.start] + edit.replacement.encode() + source[edit.end:]
            key = f"{stack}/{path}:{edit.start}:{edit.end}:{edit.operator}:{edit.replacement}"
            identifier = hashlib.sha256(key.encode()).hexdigest()[:12]
            started = time.monotonic()
            outcome, detail = "invalid", "Syntax validation failed"

            if not edit.invalid and mutated != source:
                try:
                    if stack == "backend":
                        compile(mutated, path, "exec")
                except SyntaxError:
                    pass
                else:
                    worker = scratch / f"worker-{threading.get_ident()}-{stack}"
                    if not hasattr(state, stack):
                        shutil.copytree(baseline[stack], worker)
                        setattr(state, stack, worker)
                    target = worker / path
                    target.write_bytes(mutated)
                    try:
                        result = run_tests(test_command(stack, args.node), worker, args.timeout)
                        outcome, detail = classify(stack, result)
                    except subprocess.TimeoutExpired:
                        outcome, detail = "timeout", f"Exceeded {args.timeout:g} s"
                    finally:
                        target.write_bytes(source)

            return [
                identifier, f"{stack}/{path}", edit.line, edit.column, edit.operator, original,
                edit.replacement, outcome, round(time.monotonic() - started, 3), detail.strip(),
            ]

        with (args.output / "mutants.csv").open("w", newline="") as log:
            writer = csv.writer(log, lineterminator="\n")
            writer.writerow(["id", "module", "line", "column", "operator", "before", "after", "outcome", "seconds", "detail"])
            with ThreadPoolExecutor(max_workers=args.workers) as executor:
                for index, row in enumerate(executor.map(evaluate, jobs), 1):
                    writer.writerow(row)
                    if index % 50 == 0 or index == len(jobs):
                        print(f"Evaluated {index}/{len(jobs)} mutations", flush=True)


if __name__ == "__main__":
    main()
