#include "math/calc.h"

namespace math {

core::i64 add(core::i64 a, core::i64 b) { return a + b; }

core::i64 clamp(core::i64 value, core::i64 low, core::i64 high) {
  if (value < low) return low;
  if (value > high) return high;
  return value;
}

}  // namespace math
