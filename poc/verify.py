#!/usr/bin/env python3
"""샘플 프로젝트에서 식별 스크립트가 기대한 테스트만 고르는지 검증한다.

`poc/scenarios/scenarios.json`에 변경의 유형마다 시나리오가 하나씩 있다.
시나리오는 샘플 프로젝트에 차례로 적용하는 패치와, 그 변경으로 실행되어야
하는 Google Test 스위트의 전체 이름으로 이루어진다. `expected_suites`가
`"all"`이면 전부 실행되어야 하고, 빈 목록이면 아무것도 실행되지 않아야 한다.

임시 폴더에 샘플 프로젝트를 복사하여 git 저장소로 만들고, 시나리오마다
다음을 수행한다.
    1. 패치를 적용하고 커밋한다. 빌드 디렉터리는 직전 커밋의 상태다.
    2. 빌드하기 전에 식별 스크립트를 실행한다(직전 커밋 대비).
    3. 빌드한 뒤에 식별 스크립트를 다시 실행한다.
    4. 3의 필터로 테스트를 실행하고, 실행된 스위트를 기댓값과 비교한다.

사용 예:
    python3 poc/verify.py
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCENARIO_DIR = os.path.join(HERE, "scenarios")
GIT_IDENTITY = ["-c", "user.name=verify", "-c", "user.email=verify@example.invalid"]


def run(cmd, cwd=None, check=True):
    return subprocess.run(
        cmd, cwd=cwd, check=check, capture_output=True, encoding="utf-8", errors="replace"
    )


def commit(work, message):
    run(["git", "add", "-A"], cwd=work)
    run(["git"] + GIT_IDENTITY + ["commit", "-q", "-m", message], cwd=work)


def identify(script, work, build_dir):
    out = run(
        [sys.executable, script, "--repo", work, "--build-dir", build_dir, "--base", "HEAD~1"]
    ).stdout
    return json.loads(out)


def selection_key(result):
    return {t: e["gtest_filter"] for t, e in result["tests"].items()}


def list_suites(executable):
    """실행 파일에 들어 있는 스위트의 전체 이름을 반환한다."""
    suites = set()
    for line in run([executable, "--gtest_list_tests"]).stdout.splitlines():
        match = re.match(r"([\w/]+)\.", line)
        if match:
            suites.add(match.group(1))
    return suites


def execute(result, work):
    """선택된 테스트를 실행하고 (실행된 스위트, 테스트 수, 실패 수)를 반환한다."""
    executed, total, failures = set(), 0, 0
    for target, entry in result["tests"].items():
        report = os.path.join(work, "build", target + "-result.json")
        run(
            [entry["executable"], "--gtest_filter=" + entry["gtest_filter"], "--gtest_output=json:" + report],
            check=False,
        )
        with open(report, encoding="utf-8") as f:
            data = json.load(f)
        total += data["tests"]
        failures += data["failures"]
        executed |= {suite["name"] for suite in data["testsuites"]}
    return executed, total, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--script",
        default=os.path.join(ROOT, "scripts", "impacted_tests.py"),
        help="검증할 식별 스크립트의 경로 (기본값: scripts/impacted_tests.py)",
    )
    parser.add_argument("--target", default="unit_tests", help="빌드할 테스트 타깃")
    args = parser.parse_args()

    script = os.path.abspath(args.script)
    with open(os.path.join(SCENARIO_DIR, "scenarios.json"), encoding="utf-8") as f:
        items = json.load(f)

    work = tempfile.mkdtemp(prefix="impacted-verify-")
    build_dir = os.path.join(work, "build")
    failed = 0
    try:
        # 패치의 경로가 저장소 루트를 기준으로 하므로 같은 폴더 구조로 복사한다.
        shutil.copytree(
            os.path.join(ROOT, "sample"),
            os.path.join(work, "sample"),
            ignore=shutil.ignore_patterns("build"),
        )
        with open(os.path.join(work, ".gitignore"), "w", encoding="utf-8") as f:
            f.write("build/\n")
        run(["git", "init", "-q"], cwd=work)
        commit(work, "base")

        run(["cmake", "-S", os.path.join(work, "sample"), "-B", build_dir, "-G", "Ninja",
             "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_CXX_COMPILER=" + os.environ.get("CXX", "clang++")])
        run(["ninja", "-C", build_dir, args.target])

        for item in items:
            run(["git", "apply", os.path.join(SCENARIO_DIR, item["patch"])], cwd=work)
            commit(work, item["title"])
            before = identify(script, work, build_dir)
            run(["ninja", "-C", build_dir, args.target])
            after = identify(script, work, build_dir)
            all_suites = list_suites(os.path.join(build_dir, args.target))

            expected = all_suites if item["expected_suites"] == "all" else set(item["expected_suites"])
            executed, total, failures = execute(after, work)
            ok = executed == expected and failures == 0
            failed += 0 if ok else 1

            print("%s %s" % ("PASS" if ok else "FAIL", item["patch"]))
            print("     %s" % item["description"])
            print("     실행한 스위트: %d/%d개 (테스트 %d개, 실패 %d개)%s" % (
                len(executed), len(all_suites), total, failures,
                "  [전체 실행]" if after["run_all"] else ""))
            if executed != expected:
                print("     기대: %s" % sorted(expected))
                print("     실제: %s" % sorted(executed))
            if selection_key(before) != selection_key(after):
                print("     참고: 빌드하기 전의 선택이 빌드한 뒤와 다르다.")
                print("       빌드 전: %s" % selection_key(before))
                print("       빌드 후: %s" % selection_key(after))
            for warning in after["warnings"]:
                print("     경고: " + warning)
    except subprocess.CalledProcessError as error:
        sys.stderr.write("명령이 실패했다: %s\n%s\n%s\n" % (" ".join(error.cmd), error.stdout, error.stderr))
        return 2
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print()
    print("시나리오 %d개 중 %d개 통과" % (len(items), len(items) - failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
