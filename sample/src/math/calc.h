#pragma once

#include "core/types.h"

namespace math {

// 두 값을 더한다.
core::i64 add(core::i64 a, core::i64 b);
core::i64 clamp(core::i64 value, core::i64 low, core::i64 high);

}  // namespace math
