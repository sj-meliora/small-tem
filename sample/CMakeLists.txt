cmake_minimum_required(VERSION 3.20)
project(sample LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# 설치된 GoogleTest가 있으면 그것을 사용하고, 없으면 내려받는다.
find_package(GTest QUIET)
if(NOT GTest_FOUND)
  include(FetchContent)
  FetchContent_Declare(
    googletest
    GIT_REPOSITORY https://github.com/google/googletest
    GIT_TAG v1.15.2
    GIT_SHALLOW TRUE
  )
  set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(googletest)
endif()

add_library(sample_lib STATIC
  src/math/calc.cpp
  src/math/stats.cpp
  src/text/slug.cpp
  src/text/strutil.cpp
)
target_include_directories(sample_lib PUBLIC src)

# 실제 대상 환경과 같게, 모든 UT를 하나의 실행 파일로 묶는다.
add_executable(unit_tests
  tests/test_calc.cpp
  tests/test_stats.cpp
  tests/test_strutil.cpp
  tests/test_ring_buffer.cpp
  tests/test_slug.cpp
)
target_link_libraries(unit_tests PRIVATE sample_lib GTest::gtest_main)
