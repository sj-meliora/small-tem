#include <gtest/gtest.h>

#include "math/calc.h"

TEST(CalcTest, Add) { EXPECT_EQ(math::add(2, 3), 5); }

TEST(CalcTest, Clamp) {
  EXPECT_EQ(math::clamp(-1, 0, 10), 0);
  EXPECT_EQ(math::clamp(11, 0, 10), 10);
  EXPECT_EQ(math::clamp(5, 0, 10), 5);
}
