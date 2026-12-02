#include <gtest/gtest.h>

#include "text/strutil.h"

class StrUtilTest : public ::testing::Test {
 protected:
  std::string padded_ = "  hello \n";
};

TEST_F(StrUtilTest, Trim) { EXPECT_EQ(text::trim(padded_), "hello"); }

TEST_F(StrUtilTest, ToUpper) { EXPECT_EQ(text::to_upper("abc"), "ABC"); }
