#include "math/calc.h"

namespace math {

core::i64 add(core::i64 a, core::i64 b) { return a + b; }

core::i64 clamp(core::i64 value, core::i64 low, core::i64 high) {
  return value < low ? low : (value > high ? high : value);
}

}  // namespace math
