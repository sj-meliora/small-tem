#include <gtest/gtest.h>

#include "text/slug.h"

TEST(SlugTest, ReplacesSpaces) { EXPECT_EQ(text::slugify("a b c"), "a-b-c"); }
