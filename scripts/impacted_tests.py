#!/usr/bin/env python3
"""코드 변경(diff)에 영향을 받는 Google Test 스위트를 식별한다.

git이 알려 주는 변경 파일과 Ninja가 기록한 헤더 의존성(`ninja -t deps`)을
대조하여, 다시 실행해야 하는 테스트 소스와 `--gtest_filter` 문자열을 JSON으로
출력한다. 빌드 디렉터리는 한 번 이상 빌드되어 있어야 한다.

사용 예:
    python3 scripts/impacted_tests.py --repo . --build-dir build --base origin/main
"""

import argparse
import json
import os
import re
import subprocess
import sys

SOURCE_EXTS = {".c", ".cc", ".cpp", ".cxx"}
HEADER_EXTS = {".h", ".hh", ".hpp", ".hxx", ".inl"}

# 매크로 종류마다 실행할 때의 전체 이름이 다르므로 필터 패턴도 다르다.
#   TEST, TEST_F   Suite.Name
#   TEST_P         Prefix/Suite.Name/0   (접두사가 비어 있으면 Suite.Name/0)
#   TYPED_TEST     Suite/0.Name
#   TYPED_TEST_P   Prefix/Suite/0.Name   (접두사가 비어 있으면 Suite/0.Name)
FILTER_PATTERNS = {
    "TEST": ["{s}.*"],
    "TEST_F": ["{s}.*"],
    "TEST_P": ["{s}.*", "*/{s}.*"],
    "TYPED_TEST": ["{s}/*"],
    "TYPED_TEST_P": ["{s}/*", "*/{s}/*"],
}

TEST_MACRO = re.compile(
    r"^[ \t]*(TEST|TEST_F|TEST_P|TYPED_TEST|TYPED_TEST_P)\s*\(\s*([A-Za-z_]\w*)\s*,",
    re.MULTILINE,
)
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
TARGET_IN_OBJECT = re.compile(r"CMakeFiles/(.+?)\.dir/")


def run(cmd, cwd=None):
    result = subprocess.run(
        cmd, cwd=cwd, check=True, capture_output=True, encoding="utf-8", errors="replace"
    )
    return result.stdout


def is_build_file(path):
    name = os.path.basename(path)
    return name == "CMakeLists.txt" or name.endswith(".cmake")


def ext(path):
    return os.path.splitext(path)[1].lower()


def stem(path):
    return os.path.splitext(os.path.basename(path))[0]


def collect_changed_files(root, base):
    """기준 커밋 이후에 바뀐 파일을 저장소 루트 기준의 경로로 반환한다.

    커밋된 변경, 커밋하지 않은 변경, 추적되지 않는 새 파일을 모두 포함한다.
    """
    merge_base = run(["git", "merge-base", "HEAD", base], cwd=root).strip()
    tracked = run(["git", "diff", "--name-only", "--no-renames", merge_base], cwd=root)
    untracked = run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root)
    files = {line for line in (tracked + untracked).splitlines() if line}
    return merge_base, sorted(files)


def read_ninja_deps(root, build_dir):
    """오브젝트 파일마다 (소스, 저장소 안의 의존 파일 집합)을 반환한다.

    이 부분이 빌드 환경에 의존하는 유일한 지점이다. 빌드 환경이 바뀌면
    같은 형태의 값을 반환하는 함수로 교체한다.
    """
    build_prefix = os.path.relpath(build_dir, root) + os.sep
    objects = {}
    current = None
    for line in run(["ninja", "-C", build_dir, "-t", "deps"]).splitlines():
        if not line.strip():
            current = None
        elif not line[0].isspace():
            current = line.split(": #deps", 1)[0]
            objects[current] = []
        elif current is not None:
            path = os.path.normpath(os.path.join(build_dir, line.strip()))
            rel = os.path.relpath(path, root)
            # 저장소 밖의 파일(시스템 헤더)과 빌드 산출물은 제외한다.
            if not rel.startswith("..") and not rel.startswith(build_prefix):
                objects[current].append(rel.replace(os.sep, "/"))
    result = {}
    for obj, deps in objects.items():
        # 컴파일러가 기록하는 첫 번째 의존 파일이 그 오브젝트의 소스다.
        if deps and ext(deps[0]) in SOURCE_EXTS:
            result[obj] = (deps[0], set(deps))
    return result


class SuiteReader:
    """테스트 소스에서 스위트 이름과 매크로 종류를 추출한다."""

    def __init__(self, root):
        self.root = root
        self.cache = {}

    def suites(self, rel_path):
        if rel_path not in self.cache:
            found = {}
            try:
                with open(os.path.join(self.root, rel_path), encoding="utf-8", errors="replace") as f:
                    text = COMMENT.sub("", f.read())
                for kind, suite in TEST_MACRO.findall(text):
                    found.setdefault(suite, set()).add(kind)
            except OSError:
                pass  # 삭제된 파일이다.
            self.cache[rel_path] = found
        return self.cache[rel_path]


def propagate(changed, objects, reader):
    """변경의 영향을 받는 테스트 소스를 찾는다.

    테스트가 아닌 소스가 영향을 받으면 이름이 같은 헤더도 영향을 받은 것으로
    취급하고, 더 늘어나지 않을 때까지 반복한다. 헤더는 그대로인데 구현만
    다른 모듈에 의존하는 경우(예: b.cpp만 a.h를 포함)를 놓치지 않기 위해서다.
    """
    dependents = {}
    for obj, (_, deps) in objects.items():
        for dep in deps:
            dependents.setdefault(dep, []).append(obj)

    affected = set(changed)
    queue = list(changed)
    visited = set()
    selected = {}  # 테스트 소스 -> (오브젝트, 선택된 원인이 된 파일들)
    affected_sources = []
    unpaired = []
    while queue:
        path = queue.pop()
        for obj in dependents.get(path, []):
            if obj in visited:
                continue
            visited.add(obj)
            source, deps = objects[obj]
            if reader.suites(source):
                selected[source] = (obj, sorted(deps & affected))
                continue
            affected_sources.append(source)
            paired = [d for d in deps if ext(d) in HEADER_EXTS and stem(d) == stem(source)]
            if not paired:
                unpaired.append(source)
            for header in paired:
                if header not in affected:
                    affected.add(header)
                    queue.append(header)
    return selected, sorted(affected_sources), sorted(unpaired)


def target_of(obj):
    match = TARGET_IN_OBJECT.search(obj)
    return match.group(1) if match else None


def executable_of(build_dir, obj):
    """오브젝트를 링크하는 산출물의 경로를 Ninja에 조회한다."""
    lines = run(["ninja", "-C", build_dir, "-t", "query", obj]).splitlines()
    try:
        output = lines[lines.index("  outputs:") + 1].strip()
    except (ValueError, IndexError):
        return None
    return os.path.join(build_dir, output)


def build_filter(suite_maps):
    patterns = set()
    for suites in suite_maps:
        for suite, kinds in suites.items():
            for kind in kinds:
                patterns.update(p.format(s=suite) for p in FILTER_PATTERNS[kind])
    return ":".join(sorted(patterns))


def analyze(root, build_dir, base):
    merge_base, changed = collect_changed_files(root, base)
    objects = read_ninja_deps(root, build_dir)
    reader = SuiteReader(root)
    known_files = set()
    for _, deps in objects.values():
        known_files |= deps

    selected, affected_sources, unpaired = propagate(changed, objects, reader)

    # 빌드에 포함된 모든 테스트 소스를 타깃별로 정리한다.
    test_objects = {}  # 타깃 -> {소스: 오브젝트}
    for obj, (source, _) in objects.items():
        if reader.suites(source):
            test_objects.setdefault(target_of(obj), {})[source] = obj

    run_all_reasons = []
    new_test_sources = []
    unmapped_sources = []
    ignored_files = []
    for path in changed:
        if path in known_files:
            continue
        if is_build_file(path):
            run_all_reasons.append("빌드 설정 파일이 바뀌었다: " + path)
        elif ext(path) in SOURCE_EXTS | HEADER_EXTS:
            if not os.path.exists(os.path.join(root, path)):
                ignored_files.append(path)  # 빌드된 적이 없고 지금도 없는 파일이다.
            elif reader.suites(path):
                new_test_sources.append(path)
            else:
                unmapped_sources.append(path)
        else:
            ignored_files.append(path)

    warnings = []
    if not objects:
        warnings.append("의존성 정보가 비어 있다. 빌드 디렉터리를 먼저 빌드해야 한다.")
    for source in unpaired:
        warnings.append(
            "이름이 같은 헤더가 없어서 영향을 더 추적하지 못했다: " + source
        )
    for path in unmapped_sources:
        warnings.append("빌드된 적이 없어서 의존 관계를 알 수 없다: " + path)

    tests = {}
    run_all = bool(run_all_reasons)
    if run_all:
        for target, sources in test_objects.items():
            tests[target] = {
                "sources": {s: {"suites": sorted(reader.suites(s)), "via": []} for s in sorted(sources)},
                "gtest_filter": "*",
                "_object": next(iter(sources.values())),
            }
    else:
        for source, (obj, via) in sorted(selected.items()):
            entry = tests.setdefault(target_of(obj), {"sources": {}, "_object": obj})
            entry["sources"][source] = {"suites": sorted(reader.suites(source)), "via": via}
        if new_test_sources:
            if len(test_objects) == 1:
                # 테스트 타깃이 하나뿐이면 새 테스트 소스도 그 타깃에 속한다고 본다.
                target, sources = next(iter(test_objects.items()))
                entry = tests.setdefault(
                    target, {"sources": {}, "_object": next(iter(sources.values()))}
                )
                for path in new_test_sources:
                    entry["sources"][path] = {"suites": sorted(reader.suites(path)), "via": [path]}
            else:
                for path in new_test_sources:
                    warnings.append(
                        "새 테스트 소스가 속한 타깃을 알 수 없다. 빌드한 뒤에 다시 실행해야 한다: " + path
                    )
        for entry in tests.values():
            entry["gtest_filter"] = build_filter(reader.suites(s) for s in entry["sources"])

    for entry in tests.values():
        entry["executable"] = executable_of(build_dir, entry.pop("_object"))

    return {
        "base": merge_base,
        "changed_files": changed,
        "ignored_files": sorted(ignored_files),
        "affected_sources": affected_sources,
        "run_all": run_all,
        "run_all_reasons": run_all_reasons,
        "tests": tests,
        "warnings": warnings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", default=".", help="git 저장소 안의 경로 (기본값: 현재 폴더)")
    parser.add_argument("--build-dir", required=True, help="Ninja 빌드 디렉터리")
    parser.add_argument("--base", default="origin/main", help="비교 기준 (기본값: origin/main)")
    parser.add_argument("--output", help="결과를 기록할 파일 (생략하면 표준 출력)")
    args = parser.parse_args()

    try:
        root = run(["git", "rev-parse", "--show-toplevel"], cwd=args.repo).strip()
        result = analyze(root, os.path.abspath(args.build_dir), args.base)
    except subprocess.CalledProcessError as error:
        sys.stderr.write("명령이 실패했다: %s\n%s\n" % (" ".join(error.cmd), error.stderr))
        return 2

    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
