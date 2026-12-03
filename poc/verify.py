#!/usr/bin/env python3
"""이 브랜치의 시나리오 커밋마다 실행 스크립트가 기대한 테스트만 실행하는지 검증한다.

커밋 메시지에 `Expected-Suites:` 줄이 있는 커밋이 시나리오다. 값은 실제로
실행되어야 하는 Google Test 스위트의 전체 이름을 쉼표로 나열한 것이고,
`(none)`은 아무것도 실행하지 않음을, `(all)`은 전부 실행함을 뜻한다.

시나리오마다 임시 작업 폴더에서 그 커밋을 체크아웃하고, 직전 커밋을 기준으로
실행 스크립트(`run_impacted_tests.py`)를 실행한다. 빌드 디렉터리는 직전
커밋까지 빌드된 상태다. 그런 다음 실행 스크립트가 기록한 결과를 다음과
비교한다.
    - 실행된 스위트가 기댓값과 같은가.
    - 실행한 테스트의 수와 전체 테스트의 수가, 테스트 실행 파일에서 직접
      센 값과 같은가.
    - 종료 코드가 0인가.

사용 예:
    python3 poc/verify.py --runner /path/to/scripts/run_impacted_tests.py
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


def count_tests(executable):
    """실행 파일에 들어 있는 테스트의 수를 스위트별로 반환한다."""
    counts = {}
    suite = None
    for line in run([executable, "--gtest_list_tests"]).stdout.splitlines():
        match = re.match(r"([\w/]+)\.", line)
        if match:
            suite = match.group(1)
            counts[suite] = 0
        elif suite and line.startswith("  "):
            counts[suite] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--runner", required=True, help="검증할 run_impacted_tests.py의 경로")
    parser.add_argument("--base", default="origin/main", help="시나리오를 찾기 시작할 기준 (기본값: origin/main)")
    parser.add_argument("--target", default="unit_tests", help="테스트 타깃")
    args = parser.parse_args()

    repo = run(["git", "rev-parse", "--show-toplevel"]).stdout.strip()
    runner = os.path.abspath(args.runner)
    items = scenarios(repo, args.base)
    if not items:
        print("시나리오 커밋이 없다.")
        return 1

    work = tempfile.mkdtemp(prefix="impacted-verify-")
    build_dir = os.path.join(work, "sample", "build")
    report_path = os.path.join(build_dir, "report.json")
    failed = 0
    try:
        run(["git", "worktree", "add", "--detach", work, items[0][0] + "~1"], cwd=repo)
        run(["cmake", "-S", os.path.join(work, "sample"), "-B", build_dir, "-G", "Ninja",
             "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_CXX_COMPILER=" + os.environ.get("CXX", "clang++")])
        run(["ninja", "-C", build_dir, args.target])

        for sha, subject, expected_text in items:
            run(["git", "checkout", "--detach", sha], cwd=work)
            completed = run(
                [sys.executable, runner, "--repo", work, "--build-dir", build_dir,
                 "--base", "HEAD~1", "--report", report_path],
                check=False,
            )
            if not os.path.isfile(report_path):
                print("FAIL %s  %s" % (sha[:7], subject))
                print("     실행 스크립트가 결과를 남기지 않았다(종료 코드 %d)." % completed.returncode)
                print(completed.stdout + completed.stderr)
                failed += 1
                continue
            with open(report_path, encoding="utf-8") as f:
                report = json.load(f)
            os.remove(report_path)

            counts = count_tests(os.path.join(build_dir, args.target))
            if expected_text == "(none)":
                expected = set()
            elif expected_text == "(all)":
                expected = set(counts)
            else:
                expected = {name.strip() for name in expected_text.split(",")}
            expected_count = sum(counts.get(suite, 0) for suite in expected)
            total_count = sum(counts.values())

            executed = {name.split(".")[0] for name in report["executed_tests"]}
            problems = []
            if executed != expected:
                problems.append("스위트가 다르다. 기대: %s, 실제: %s" % (sorted(expected), sorted(executed)))
            if (report["executed_count"], report["total_count"]) != (expected_count, total_count):
                problems.append("테스트의 수가 다르다. 기대: %d/%d, 실제: %d/%d" % (
                    expected_count, total_count, report["executed_count"], report["total_count"]))
            if completed.returncode != 0:
                problems.append("종료 코드가 %d이다." % completed.returncode)
            if report["failed_tests"] or report["errors"]:
                problems.append("실패: %s %s" % (report["failed_tests"], report["errors"]))
            failed += 1 if problems else 0

            print("%s %s  %s" % ("FAIL" if problems else "PASS", sha[:7], subject))
            print("     실행한 테스트: %d / %d (%.1f%%), 테스트 실행 시간: %.2f초%s" % (
                report["executed_count"], report["total_count"], report["ratio_percent"],
                report["test_seconds"], "  [전체 실행]" if report["run_all"] else ""))
            for problem in problems:
                print("     " + problem)
            for warning in report["warnings"]:
                print("     경고: " + warning)
    finally:
        run(["git", "worktree", "remove", "--force", work], cwd=repo, check=False)
        shutil.rmtree(work, ignore_errors=True)

    print()
    print("시나리오 %d개 중 %d개 통과" % (len(items), len(items) - failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
