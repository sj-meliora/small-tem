#!/usr/bin/env python3
"""이 브랜치의 시나리오 커밋마다 식별 스크립트가 기대한 테스트만 고르는지 검증한다.

커밋 메시지에 `Expected-Suites:` 줄이 있는 커밋이 시나리오다. 값은 실제로
실행되어야 하는 Google Test 스위트의 전체 이름을 쉼표로 나열한 것이고,
`(none)`은 아무것도 실행하지 않음을, `(all)`은 전부 실행함을 뜻한다.

시나리오마다 임시 작업 폴더에서 다음을 수행한다.
    1. 그 커밋을 체크아웃한다. 빌드 디렉터리는 직전 커밋의 상태다.
    2. 빌드하기 전에 식별 스크립트를 실행한다(직전 커밋 대비).
    3. 빌드한 뒤에 식별 스크립트를 다시 실행한다.
    4. 3의 필터로 테스트를 실행하고, 실행된 스위트를 기댓값과 비교한다.

사용 예:
    python3 poc/verify.py --script /path/to/impacted_tests.py
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

TRAILER = "Expected-Suites:"


def run(cmd, cwd=None, check=True):
    return subprocess.run(
        cmd, cwd=cwd, check=check, capture_output=True, encoding="utf-8", errors="replace"
    )


def scenarios(repo, base):
    """(커밋, 제목, 기대하는 스위트)를 오래된 커밋부터 반환한다."""
    log = run(["git", "log", "--reverse", "--format=%H%x1f%s%x1f%B%x1e", base + "..HEAD"], cwd=repo).stdout
    result = []
    for record in log.split("\x1e"):
        if not record.strip():
            continue
        sha, subject, body = record.strip().split("\x1f")
        for line in body.splitlines():
            if line.startswith(TRAILER):
                result.append((sha, subject, line[len(TRAILER):].strip()))
    return result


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
        report = os.path.join(work, target + "-result.json")
        run(
            [entry["executable"], "--gtest_filter=" + entry["gtest_filter"], "--gtest_output=json:" + report],
            check=False,
        )
        with open(report, encoding="utf-8") as f:
            data = json.load(f)
        os.remove(report)
        total += data["tests"]
        failures += data["failures"]
        executed |= {suite["name"] for suite in data["testsuites"]}
    return executed, total, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--script", required=True, help="검증할 impacted_tests.py의 경로")
    parser.add_argument("--base", default="origin/main", help="시나리오를 찾기 시작할 기준 (기본값: origin/main)")
    parser.add_argument("--target", default="unit_tests", help="빌드할 테스트 타깃")
    args = parser.parse_args()

    repo = run(["git", "rev-parse", "--show-toplevel"]).stdout.strip()
    script = os.path.abspath(args.script)
    items = scenarios(repo, args.base)
    if not items:
        print("시나리오 커밋이 없다.")
        return 1

    work = tempfile.mkdtemp(prefix="impacted-verify-")
    build_dir = os.path.join(work, "sample", "build")
    failed = 0
    try:
        run(["git", "worktree", "add", "--detach", work, items[0][0] + "~1"], cwd=repo)
        env_cxx = os.environ.get("CXX", "clang++")
        run(["cmake", "-S", os.path.join(work, "sample"), "-B", build_dir, "-G", "Ninja",
             "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_CXX_COMPILER=" + env_cxx])
        run(["ninja", "-C", build_dir, args.target])

        for sha, subject, expected_text in items:
            run(["git", "checkout", "--detach", sha], cwd=work)
            before = identify(script, work, build_dir)
            run(["ninja", "-C", build_dir, args.target])
            after = identify(script, work, build_dir)
            executable = os.path.join(build_dir, args.target)
            all_suites = list_suites(executable)

            if expected_text == "(none)":
                expected = set()
            elif expected_text == "(all)":
                expected = all_suites
            else:
                expected = {name.strip() for name in expected_text.split(",")}

            executed, total, failures = execute(after, work)
            ok = executed == expected and failures == 0
            failed += 0 if ok else 1

            print("%s %s  %s" % ("PASS" if ok else "FAIL", sha[:7], subject))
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
    finally:
        run(["git", "worktree", "remove", "--force", work], cwd=repo, check=False)
        shutil.rmtree(work, ignore_errors=True)

    print()
    print("시나리오 %d개 중 %d개 통과" % (len(items), len(items) - failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
