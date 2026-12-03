#include <gtest/gtest.h>

#include <utility>
#include <vector>

#include "math/stats.h"

class StatsTest
    : public ::testing::TestWithParam<std::pair<std::vector<long long>, long long>> {};

TEST_P(StatsTest, Sum) { EXPECT_EQ(math::sum(GetParam().first), GetParam().second); }

INSTANTIATE_TEST_SUITE_P(
    Basic, StatsTest,
    ::testing::Values(std::make_pair(std::vector<long long>{}, 0LL),
                      std::make_pair(std::vector<long long>{1, 2, 3}, 6LL)));
