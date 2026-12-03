#!/usr/bin/env python3
"""코드 변경(diff)에 영향을 받는 Google Test만 빌드하여 실행한다.

다음의 순서로 동작한다.
    1. 테스트 타깃을 Ninja로 빌드한다. 의존성 정보를 최신으로 만들기 위해서다.
    2. 변경에 영향을 받는 테스트를 식별한다(`impacted_tests.py`).
    3. 식별한 테스트만 필터로 지정하여 실행한다.
    4. 전체 테스트 대비 실행한 테스트의 비율과 테스트 실행 시간을 표시한다.

종료 코드는 다음과 같다.
    0  실행한 테스트가 모두 성공했거나, 실행할 테스트가 없다.
    1  실패한 테스트가 있다.
    2  빌드에 실패했거나, 도구를 실행할 수 없는 상태다.

사용 예:
    python3 scripts/run_impacted_tests.py --build-dir build --base origin/main
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree

import impacted_tests

SUITE_LINE = re.compile(r"^(\S+)\.(\s+#.*)?$")
TEST_LINE = re.compile(r"^  (\S+)")
PREFIX = "[small-tem] "


def say(message=""):
    print(PREFIX + message if message else "", flush=True)


def is_disabled(suite, test):
    """Google Test가 기본으로 실행하지 않는 테스트인지 판단한다."""
    return test.startswith("DISABLED_") or any(
        part.startswith("DISABLED_") for part in suite.split("/")
    )


def parse_test_list(text):
    """`--gtest_list_tests`의 출력에서 비활성 테스트를 제외한 전체 이름을 반환한다."""
    names = []
    suite = None
    for line in text.splitlines():
        match = SUITE_LINE.match(line)
        if match:
            suite = match.group(1)
            continue
        match = TEST_LINE.match(line)
        if match and suite is not None and not is_disabled(suite, match.group(1)):
            names.append(suite + "." + match.group(1))
    return names


def list_tests(executable):
    result = subprocess.run(
        [executable, "--gtest_list_tests"],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    return parse_test_list(result.stdout)


def parse_result_xml(path):
    """Google Test의 XML 결과에서 (실행된 테스트, 실패한 테스트)의 전체 이름을 반환한다."""
    executed, failed = [], []
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        if case.get("status") != "run":
            continue
        name = "%s.%s" % (case.get("classname"), case.get("name"))
        executed.append(name)
        if case.find("failure") is not None or case.find("error") is not None:
            failed.append(name)
    return executed, failed


def run_tests(executable, gtest_filter, work_dir, index):
    """필터에 해당하는 테스트를 실행하고 (실행된 테스트, 실패한 테스트, 초, 오류)를 반환한다.

    필터는 명령줄 인자가 아니라 파일로 전달한다. 선택된 스위트가 많으면
    필터가 명령줄의 길이 제한을 넘을 수 있기 때문이다.
    """
    flagfile = os.path.join(work_dir, "flags-%d.txt" % index)
    result_xml = os.path.join(work_dir, "result-%d.xml" % index)
    with open(flagfile, "w", encoding="utf-8") as f:
        f.write("--gtest_filter=%s\n" % gtest_filter)
    started = time.perf_counter()
    completed = subprocess.run(
        [executable, "--gtest_flagfile=" + flagfile, "--gtest_output=xml:" + result_xml]
    )
    seconds = time.perf_counter() - started

    try:
        executed, failed = parse_result_xml(result_xml)
    except (OSError, ElementTree.ParseError):
        return [], [], seconds, "결과 파일을 남기지 않고 종료했다(종료 코드 %d)" % completed.returncode
    error = None
    if completed.returncode != 0 and not failed:
        error = "실패한 테스트는 없지만 종료 코드가 %d이다" % completed.returncode
    return executed, failed, seconds, error


def build(build_dir, targets):
    command = ["ninja", "-C", build_dir] + targets
    say("빌드: " + " ".join(command))
    return subprocess.run(command).returncode == 0


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", default=".", help="git 저장소 안의 경로 (기본값: 현재 폴더)")
    parser.add_argument("--build-dir", default="build", help="Ninja 빌드 디렉터리 (기본값: build)")
    parser.add_argument("--base", default="origin/main", help="비교 기준 (기본값: origin/main)")
    parser.add_argument(
        "--target", action="append", default=[],
        help="빌드할 타깃. 여러 번 지정할 수 있다 (기본값: 의존성 정보에서 찾은 테스트 타깃)",
    )
    parser.add_argument("--no-build", action="store_true", help="빌드를 생략한다")
    parser.add_argument("--report", help="결과를 JSON으로 기록할 파일")
    args = parser.parse_args()

    build_dir = os.path.abspath(args.build_dir)
    if not os.path.isfile(os.path.join(build_dir, "build.ninja")):
        say("빌드 디렉터리에 build.ninja가 없다: " + build_dir)
        say("CMake로 빌드 디렉터리를 먼저 구성해야 한다.")
        return 2

    work_dir = tempfile.mkdtemp(prefix="small-tem-")
    try:
        root = impacted_tests.repo_root(args.repo)

        if not args.no_build:
            targets = args.target
            if not targets:
                # 빌드 설정이 바뀌었으면 타깃의 구성도 바뀌었을 수 있으므로 전부 빌드한다.
                before = impacted_tests.analyze(root, build_dir, args.base)
                if not before["run_all"]:
                    targets = [t for t in before["test_targets"] if t]
            if not build(build_dir, targets):
                say("빌드에 실패했다. 테스트를 실행하지 않는다.")
                return 2

        plan = impacted_tests.analyze(root, build_dir, args.base)
        say("기준 커밋: %s, 변경된 파일: %d개" % (plan["base"][:10], len(plan["changed_files"])))
        for reason in plan["run_all_reasons"]:
            say("전체 실행: " + reason)

        all_tests = []
        for target, executable in plan["test_targets"].items():
            if executable and os.path.isfile(executable):
                all_tests += list_tests(executable)
            else:
                plan["warnings"].append("실행 파일이 없어서 전체 테스트의 수에 넣지 못했다: %s" % target)

        executed, failed, errors, seconds = [], [], [], 0.0
        for index, (target, entry) in enumerate(sorted(plan["tests"].items(), key=lambda i: str(i[0]))):
            if not entry["gtest_filter"]:
                continue
            say("실행: %s (테스트 소스 %d개)" % (target, len(entry["sources"])))
            ran, bad, took, error = run_tests(entry["executable"], entry["gtest_filter"], work_dir, index)
            executed += ran
            failed += bad
            seconds += took
            if error:
                errors.append("%s: %s" % (target, error))
    except subprocess.CalledProcessError as error:
        say("명령이 실패했다: " + " ".join(error.cmd))
        sys.stderr.write(error.stderr or "")
        return 2
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    total = len(all_tests)
    ratio = (100.0 * len(executed) / total) if total else 0.0
    print(flush=True)
    say("실행한 테스트: %d / %d (%.1f%%)" % (len(executed), total, ratio))
    say("테스트 실행 시간: %.3f초" % seconds)
    say("실패한 테스트: %d개" % len(failed))
    for name in failed:
        say("  " + name)
    for error in errors:
        say("오류: " + error)
    for warning in plan["warnings"]:
        say("경고: " + warning)

    if args.report:
        report = {
            "base": plan["base"],
            "changed_files": plan["changed_files"],
            "run_all": plan["run_all"],
            "run_all_reasons": plan["run_all_reasons"],
            "executed_tests": sorted(executed),
            "executed_count": len(executed),
            "total_count": total,
            "ratio_percent": round(ratio, 1),
            "test_seconds": round(seconds, 3),
            "failed_tests": sorted(failed),
            "errors": errors,
            "warnings": plan["warnings"],
        }
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")

    return 1 if failed or errors else 0


if __name__ == "__main__":
    sys.exit(main())
