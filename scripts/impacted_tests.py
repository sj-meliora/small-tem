#!/usr/bin/env python3
"""코드 변경(diff)에 영향을 받는 Google Test 스위트를 식별한다.

git이 알려 주는 변경 파일과 Ninja가 기록한 헤더 의존성(`ninja -t deps`)을
대조하여, 다시 실행해야 하는 테스트 소스와 필터 문자열을 JSON으로 출력한다.
빌드 디렉터리는 한 번 이상 빌드되어 있어야 한다.

이 파일은 식별만 수행한다. 빌드와 실행까지 한 번에 수행하려면
`run_impacted_tests.py`를 사용한다.

사용 예:
    python3 scripts/impacted_tests.py --repo . --build-dir build --base origin/main
"""

import argparse
import json
import ntpath
import os
import posixpath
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
TARGET_IN_OBJECT = re.compile(r"CMakeFiles[/\\](.+?)\.dir[/\\]")


class PathRules:
    """운영체제에 따른 경로의 해석 방법.

    Windows에서는 Ninja가 기록한 경로와 git이 출력한 경로가 구분자와
    대소문자에서 서로 다를 수 있으므로, 비교할 때에는 `key()`가 반환하는
    값을 사용한다. Windows의 규칙을 다른 운영체제에서도 시험할 수 있도록
    `os.path`를 직접 쓰지 않고 이 클래스를 거친다.
    """

    def __init__(self, windows=None):
        self.windows = (os.name == "nt") if windows is None else windows
        self.mod = ntpath if self.windows else posixpath

    def relative(self, path, base, root):
        """`base`를 기준으로 적힌 경로를 저장소 루트 기준의 경로로 바꾼다.

        저장소 밖의 경로이면 None을 반환한다. 구분자는 항상 `/`로 통일한다.
        """
        full = self.mod.normpath(self.mod.join(base, path))
        root = self.mod.normpath(root)
        full_key, root_key = self.mod.normcase(full), self.mod.normcase(root)
        if full_key != root_key and not full_key.startswith(root_key.rstrip("\\/") + self.mod.sep):
            return None
        return full[len(root.rstrip("\\/")) + 1:].replace("\\", "/")

    def key(self, rel_path):
        """경로를 비교하는 데 사용하는 값을 반환한다."""
        rel_path = rel_path.replace("\\", "/")
        return rel_path.lower() if self.windows else rel_path


def run(cmd, cwd=None):
    result = subprocess.run(
        cmd, cwd=cwd, check=True, capture_output=True, encoding="utf-8", errors="replace"
    )
    return result.stdout


def is_build_file(path):
    name = path.rsplit("/", 1)[-1]
    return name == "CMakeLists.txt" or name.lower().endswith(".cmake")


def ext(path):
    return posixpath.splitext(path)[1].lower()


def stem(path):
    return posixpath.splitext(posixpath.basename(path))[0]


def collect_changed_files(root, base):
    """기준 커밋 이후에 바뀐 파일을 저장소 루트 기준의 경로로 반환한다.

    커밋된 변경, 커밋하지 않은 변경, 추적되지 않는 새 파일을 모두 포함한다.
    """
    merge_base = run(["git", "merge-base", "HEAD", base], cwd=root).strip()
    tracked = run(["git", "diff", "--name-only", "--no-renames", "-z", merge_base], cwd=root)
    untracked = run(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=root)
    files = {name for name in (tracked + untracked).split("\0") if name}
    return merge_base, sorted(files)


def parse_ninja_deps(text, root, build_dir, rules):
    """`ninja -t deps`의 출력을 {오브젝트: (소스, [저장소 안의 의존 파일])}로 바꾼다.

    저장소 밖의 파일(시스템 헤더)과 빌드 디렉터리 안의 파일은 제외한다.
    """
    build_rel = rules.relative(build_dir, root, root)
    build_prefix = rules.key(build_rel) + "/" if build_rel else None
    objects = {}
    current = None
    for line in text.splitlines():
        if not line.strip():
            current = None
        elif not line[0].isspace():
            current = line.split(": #deps", 1)[0]
            objects[current] = []
        elif current is not None:
            rel = rules.relative(line.strip(), build_dir, root)
            if rel is None:
                continue
            if build_prefix and rules.key(rel).startswith(build_prefix):
                continue
            objects[current].append(rel)
    result = {}
    for obj, deps in objects.items():
        # 컴파일러가 기록하는 첫 번째 의존 파일이 그 오브젝트의 소스다.
        if deps and ext(deps[0]) in SOURCE_EXTS:
            result[obj] = (deps[0], deps)
    return result


def read_ninja_deps(root, build_dir, rules):
    """빌드 환경에 의존하는 유일한 지점이다.

    빌드 환경이 바뀌면 `parse_ninja_deps`와 같은 형태의 값을 반환하는
    함수로 교체한다.
    """
    return parse_ninja_deps(run(["ninja", "-C", build_dir, "-t", "deps"]), root, build_dir, rules)


def extract_suites(text):
    """소스의 내용에서 {스위트 이름: {매크로 종류}}를 추출한다."""
    found = {}
    for kind, suite in TEST_MACRO.findall(COMMENT.sub("", text)):
        found.setdefault(suite, set()).add(kind)
    return found


class SuiteReader:
    """테스트 소스에서 스위트 이름과 매크로 종류를 읽는다."""

    def __init__(self, root):
        self.root = root
        self.cache = {}

    def suites(self, rel_path):
        if rel_path not in self.cache:
            try:
                with open(os.path.join(self.root, rel_path), encoding="utf-8", errors="replace") as f:
                    self.cache[rel_path] = extract_suites(f.read())
            except OSError:
                self.cache[rel_path] = {}  # 삭제된 파일이다.
        return self.cache[rel_path]


def propagate(changed, objects, is_test, rules):
    """변경의 영향을 받는 테스트 소스를 찾는다.

    테스트가 아닌 소스가 영향을 받으면 이름이 같은 헤더도 영향을 받은 것으로
    취급하고, 더 늘어나지 않을 때까지 반복한다. 헤더는 그대로인데 구현만
    다른 모듈에 의존하는 경우(예: b.cpp만 a.h를 포함)를 놓치지 않기 위해서다.

    반환값은 ({테스트 소스: (오브젝트, 원인이 된 파일들)}, 영향을 받은 소스,
    이름이 같은 헤더가 없어서 더 추적하지 못한 소스)이다.
    """
    dependents = {}
    for obj, (_, deps) in objects.items():
        for dep in deps:
            dependents.setdefault(rules.key(dep), []).append(obj)

    affected = {rules.key(path) for path in changed}
    queue = list(affected)
    visited = set()
    selected = {}
    affected_sources = []
    unpaired = []
    while queue:
        for obj in dependents.get(queue.pop(), []):
            if obj in visited:
                continue
            visited.add(obj)
            source, deps = objects[obj]
            if is_test(source):
                selected[source] = (obj, sorted(d for d in deps if rules.key(d) in affected))
                continue
            affected_sources.append(source)
            paired = [
                d for d in deps
                if ext(d) in HEADER_EXTS and rules.key(stem(d)) == rules.key(stem(source))
            ]
            if not paired:
                unpaired.append(source)
            for header in paired:
                if rules.key(header) not in affected:
                    affected.add(rules.key(header))
                    queue.append(rules.key(header))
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
    return os.path.normpath(os.path.join(build_dir, output))


def build_filter(suite_maps):
    patterns = set()
    for suites in suite_maps:
        for suite, kinds in suites.items():
            for kind in kinds:
                patterns.update(p.format(s=suite) for p in FILTER_PATTERNS[kind])
    return ":".join(sorted(patterns))


def analyze(root, build_dir, base, rules=None):
    rules = rules or PathRules()
    merge_base, changed = collect_changed_files(root, base)
    objects = read_ninja_deps(root, build_dir, rules)
    reader = SuiteReader(root)
    known_files = set()
    for _, deps in objects.values():
        known_files.update(rules.key(d) for d in deps)

    selected, affected_sources, unpaired = propagate(
        changed, objects, lambda source: bool(reader.suites(source)), rules
    )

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
        if rules.key(path) in known_files:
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
        warnings.append("이름이 같은 헤더가 없어서 영향을 더 추적하지 못했다: " + source)
    for path in unmapped_sources:
        warnings.append("빌드된 적이 없어서 의존 관계를 알 수 없다: " + path)

    tests = {}
    run_all = bool(run_all_reasons)
    if run_all:
        for target, sources in test_objects.items():
            tests[target] = {
                "sources": {s: {"suites": sorted(reader.suites(s)), "via": []} for s in sorted(sources)},
                "gtest_filter": "*",
            }
    else:
        for source, (obj, via) in sorted(selected.items()):
            entry = tests.setdefault(target_of(obj), {"sources": {}})
            entry["sources"][source] = {"suites": sorted(reader.suites(source)), "via": via}
        if new_test_sources:
            if len(test_objects) == 1:
                # 테스트 타깃이 하나뿐이면 새 테스트 소스도 그 타깃에 속한다고 본다.
                entry = tests.setdefault(next(iter(test_objects)), {"sources": {}})
                for path in new_test_sources:
                    entry["sources"][path] = {"suites": sorted(reader.suites(path)), "via": [path]}
            else:
                for path in new_test_sources:
                    warnings.append(
                        "새 테스트 소스가 속한 타깃을 알 수 없다. 빌드한 뒤에 다시 실행해야 한다: " + path
                    )
        for entry in tests.values():
            entry["gtest_filter"] = build_filter(reader.suites(s) for s in entry["sources"])

    # 전체 테스트의 수를 세려면 선택되지 않은 타깃의 실행 파일도 알아야 한다.
    test_targets = {
        target: executable_of(build_dir, next(iter(sources.values())))
        for target, sources in sorted(test_objects.items(), key=lambda item: str(item[0]))
    }
    for target, entry in tests.items():
        entry["executable"] = test_targets[target]

    return {
        "base": merge_base,
        "changed_files": changed,
        "ignored_files": sorted(ignored_files),
        "affected_sources": affected_sources,
        "run_all": run_all,
        "run_all_reasons": run_all_reasons,
        "tests": tests,
        "test_targets": test_targets,
        "warnings": warnings,
    }


def repo_root(path):
    return run(["git", "rev-parse", "--show-toplevel"], cwd=path).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", default=".", help="git 저장소 안의 경로 (기본값: 현재 폴더)")
    parser.add_argument("--build-dir", required=True, help="Ninja 빌드 디렉터리")
    parser.add_argument("--base", default="origin/main", help="비교 기준 (기본값: origin/main)")
    parser.add_argument("--output", help="결과를 기록할 파일 (생략하면 표준 출력)")
    args = parser.parse_args()

    try:
        result = analyze(repo_root(args.repo), os.path.abspath(args.build_dir), args.base)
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
