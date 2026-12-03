#include "math/stats.h"

#include "math/calc.h"

namespace math {

long long sum(const std::vector<long long>& values) {
  long long total = 0;
  for (long long v : values) total = add(total, v);
  return total;
}

}  // namespace math
