"""빌드 환경 없이 확인할 수 있는 부분의 단위 테스트.

실행 방법:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import impacted_tests  # noqa: E402
import run_impacted_tests  # noqa: E402

WINDOWS_DEPS = """\
CMakeFiles/sample_lib.dir/src/math/calc.cpp.obj: #deps 3, deps mtime 1 (VALID)
    C:/Work/Repo/src/math/calc.cpp
    C:\\Work\\Repo\\src\\math\\Calc.h
    C:\\Program Files\\LLVM\\include\\vector

CMakeFiles/sample_lib.dir/src/math/stats.cpp.obj: #deps 3, deps mtime 1 (VALID)
    ..\\src\\math\\stats.cpp
    ..\\src\\math\\stats.h
    ..\\src\\math\\calc.h

CMakeFiles/unit_tests.dir/tests/test_stats.cpp.obj: #deps 3, deps mtime 1 (VALID)
    c:\\work\\repo\\tests\\test_stats.cpp
    c:\\work\\repo\\src\\math\\stats.h
    C:\\Work\\Repo\\build\\_deps\\googletest-src\\gtest.h

CMakeFiles/unit_tests.dir/tests/test_text.cpp.obj: #deps 2, deps mtime 1 (VALID)
    C:\\Work\\Repo\\tests\\test_text.cpp
    C:\\Work\\Repo\\src\\text\\strutil.h

_deps/googletest-build/CMakeFiles/gtest.dir/src/gtest-all.cc.obj: #deps 1, deps mtime 1 (VALID)
    C:\\Work\\Repo\\build\\_deps\\googletest-src\\src\\gtest-all.cc
"""


class WindowsPathTest(unittest.TestCase):
    """Windows의 경로 규칙을 다른 운영체제에서 흉내 내어 확인한다."""

    def setUp(self):
        self.rules = impacted_tests.PathRules(windows=True)
        self.objects = impacted_tests.parse_ninja_deps(
            WINDOWS_DEPS, "C:/Work/Repo", "C:\\Work\\Repo\\build", self.rules
        )

    def test_paths_are_relative_to_the_repository(self):
        source, deps = self.objects["CMakeFiles/sample_lib.dir/src/math/calc.cpp.obj"]
        self.assertEqual(source, "src/math/calc.cpp")
        self.assertEqual(deps, ["src/math/calc.cpp", "src/math/Calc.h"])

    def test_paths_relative_to_the_build_directory_are_resolved(self):
        source, deps = self.objects["CMakeFiles/sample_lib.dir/src/math/stats.cpp.obj"]
        self.assertEqual(deps, ["src/math/stats.cpp", "src/math/stats.h", "src/math/calc.h"])

    def test_files_in_the_build_directory_are_excluded(self):
        self.assertNotIn(
            "_deps/googletest-build/CMakeFiles/gtest.dir/src/gtest-all.cc.obj", self.objects
        )
        _, deps = self.objects["CMakeFiles/unit_tests.dir/tests/test_stats.cpp.obj"]
        self.assertEqual(deps, ["tests/test_stats.cpp", "src/math/stats.h"])

    def test_selection_ignores_case_and_separator_differences(self):
        # git은 실제 대소문자와 `/` 구분자로 경로를 출력한다.
        selected, affected, unpaired = impacted_tests.propagate(
            ["src/math/calc.cpp"], self.objects, lambda s: s.startswith("tests/"), self.rules
        )
        self.assertEqual(list(selected), ["tests/test_stats.cpp"])
        self.assertEqual(affected, ["src/math/calc.cpp", "src/math/stats.cpp"])
        self.assertEqual(unpaired, [])

    def test_target_name_with_backslashes(self):
        self.assertEqual(
            impacted_tests.target_of("tests\\CMakeFiles\\unit_tests.dir\\test_a.cpp.obj"), "unit_tests"
        )


class PosixPathTest(unittest.TestCase):
    def test_case_is_significant(self):
        rules = impacted_tests.PathRules(windows=False)
        objects = impacted_tests.parse_ninja_deps(
            "a.o: #deps 2, deps mtime 1 (VALID)\n    /repo/src/a.cpp\n    /repo/src/A.h\n",
            "/repo", "/repo/build", rules,
        )
        selected, _, _ = impacted_tests.propagate(["src/a.h"], objects, lambda s: True, rules)
        self.assertEqual(selected, {})


class SuiteTest(unittest.TestCase):
    def test_macros_in_comments_are_ignored(self):
        text = """
        // TEST(Commented, A) {}
        /* TEST_F(Blocked, B) {} */
        TEST(Real, A) {}
        TEST_P(Param, B) {}
          TYPED_TEST(Typed, C) {}
        TYPED_TEST_P(TypedParam, D) {}
        INSTANTIATE_TEST_SUITE_P(Prefix, Param, ::testing::Values(1));
        """
        self.assertEqual(
            impacted_tests.extract_suites(text),
            {"Real": {"TEST"}, "Param": {"TEST_P"}, "Typed": {"TYPED_TEST"}, "TypedParam": {"TYPED_TEST_P"}},
        )

    def test_filter_patterns_depend_on_the_macro(self):
        suites = {"A": {"TEST"}, "B": {"TEST_P"}, "C": {"TYPED_TEST"}, "D": {"TYPED_TEST_P"}}
        self.assertEqual(
            impacted_tests.build_filter([suites]), "*/B.*:*/D/*:A.*:B.*:C/*:D/*"
        )


class TestListTest(unittest.TestCase):
    def test_disabled_tests_are_not_counted(self):
        text = (
            "Running main() from gtest_main.cc\n"
            "CalcTest.\n"
            "  Add\n"
            "  DISABLED_Slow\n"
            "DISABLED_OldTest.\n"
            "  Works\n"
            "Basic/StatsTest.\n"
            "  Sum/0  # GetParam() = ({}, 0)\n"
            "RingBufferTest/0.  # TypeParam = int\n"
            "  Keeps\n"
        )
        self.assertEqual(
            run_impacted_tests.parse_test_list(text),
            ["CalcTest.Add", "Basic/StatsTest.Sum/0", "RingBufferTest/0.Keeps"],
        )


if __name__ == "__main__":
    unittest.main()
