"""Run every Muse command's self-test against what is installed.

    selftest.py                 run the tests (self_update.sh does, after installing)
    selftest.py --check DIR     only check that DIR/selftests covers DIR/commands.d

Each command brick.<name> needs selftests/brick.<name>.json, one of:

    {"cases": [{"params": {...}, "ok": true, "has": ["key", ...]},
               {"params": {...}, "ok": false}]}
    {"untested": "why this command cannot be tested safely"}

A case runs the command exactly as musegadget does: the installed exec line,
the parameters as one JSON object on stdin. "ok": true expects exit 0 and a
JSON object on stdout holding every key in "has"; "ok": false expects a
refusal (non-zero exit). Cases must be safe to run at any time: no sound, no
light, no buzz, nothing left on the Muse screen. For a command that acts,
test what it refuses (a missing or wrong parameter) or mark it untested.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

BM = Path("/mnt/UDISK/brick-muse")
# Without these Muse could not look at or repair the Brick.
REQUIRED = ("brick.status", "brick.self_update", "brick.self_update_status", "brick.restore_original")


def load_tests(top: Path) -> tuple:
    problems, tests = [], {}
    names = sorted(p.name[:-5] for p in (top / "commands.d").glob("*.json"))
    for name in names:
        path = top / "selftests" / f"{name}.json"
        try:
            test = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            problems.append(f"FAIL {name}: no self-test file selftests/{name}.json")
            continue
        except ValueError as exc:
            problems.append(f"FAIL {name}: selftests/{name}.json is not valid JSON ({exc})")
            continue
        cases = test.get("cases")
        if isinstance(test.get("untested"), str) and test["untested"].strip() and cases is None:
            tests[name] = None
        elif (isinstance(cases, list) and cases and all(
                isinstance(c, dict) and isinstance(c.get("params"), dict) and isinstance(c.get("ok"), bool)
                and isinstance(c.get("has", []), list) for c in cases)):
            tests[name] = cases
        else:
            problems.append(f"FAIL {name}: selftests/{name}.json needs \"cases\" (each with params and ok) "
                            "or \"untested\" with a reason")
    for name in REQUIRED:
        if name not in names:
            problems.append(f"FAIL {name}: the command is missing")
    return problems, tests


def run_case(name: str, argv: list, case: dict) -> str:
    try:
        done = subprocess.run(argv, input=json.dumps(case["params"]), capture_output=True, text=True, timeout=40)
    except subprocess.TimeoutExpired:
        return "took more than 40 s"
    if not case["ok"]:
        return "" if done.returncode != 0 else f"should have refused {case['params']} but succeeded"
    if done.returncode != 0:
        return f"failed: {(done.stderr or done.stdout).strip()[:300]}"
    try:
        result = json.loads(done.stdout)
    except ValueError:
        return f"did not print JSON: {done.stdout.strip()[:200]}"
    missing = [key for key in case.get("has", []) if key not in result]
    return f"result lacks {missing}: {done.stdout.strip()[:200]}" if missing else ""


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        problems, tests = load_tests(Path(sys.argv[2]))
        print("\n".join(problems) or f"self-tests cover all {len(tests)} commands")
        return 1 if problems else 0

    problems, tests = load_tests(BM)
    # The commands as the service will load them (ownership and permissions included).
    from musegadget import commands
    loaded = {c.name: c for c in commands.load(BM / "commands.d")}
    for name in tests:
        if name not in loaded:
            problems.append(f"FAIL {name}: musegadget does not load it (see the service log)")
    spec = loaded.get("brick.self_update")
    if spec and "/mnt/UDISK/brick-muse/brick_cmd.py" not in spec.argv:
        problems.append("FAIL brick.self_update: must run the installed brick_cmd.py")
    for name, cases in sorted(tests.items()):
        if name not in loaded:
            continue
        if cases is None:
            print(f"skip {name} (untested)")
            continue
        for case in cases:
            why = run_case(name, list(loaded[name].argv), case)
            if why:
                problems.append(f"FAIL {name} {json.dumps(case['params'], ensure_ascii=False)}: {why}")
            else:
                print(f"ok   {name} {json.dumps(case['params'], ensure_ascii=False)}")
    print("\n".join(problems) or "all self-tests passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
