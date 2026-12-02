#pragma once

#include <string>

namespace text {

std::string to_upper(const std::string& s);
// 앞뒤의 공백 문자를 제거한다.
std::string trim(const std::string& s);

}  // namespace text
