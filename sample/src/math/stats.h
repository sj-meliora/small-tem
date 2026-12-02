#pragma once

#include <vector>

namespace math {

// 헤더는 calc.h를 포함하지 않는다. 구현(stats.cpp)만 calc에 의존한다.
long long sum(const std::vector<long long>& values);

}  // namespace math
