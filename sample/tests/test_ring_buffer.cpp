#include <gtest/gtest.h>

#include "container/ring_buffer.h"

template <typename T>
class RingBufferTest : public ::testing::Test {};

using ElementTypes = ::testing::Types<int, long long>;
TYPED_TEST_SUITE(RingBufferTest, ElementTypes);

TYPED_TEST(RingBufferTest, KeepsLatestElements) {
  container::RingBuffer<TypeParam, 2> buffer;
  buffer.push(1);
  buffer.push(2);
  buffer.push(3);
  EXPECT_EQ(buffer.size(), 2u);
  EXPECT_EQ(buffer.front(), 2);
}

TYPED_TEST(RingBufferTest, StartsEmpty) {
  container::RingBuffer<TypeParam, 2> buffer;
  EXPECT_EQ(buffer.size(), 0u);
}
