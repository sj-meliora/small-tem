#include "text/slug.h"

namespace text {

std::string slugify(const std::string& s) {
  std::string out = s;
  for (char& c : out) {
    if (c == ' ') c = '-';
  }
  return out;
}

}  // namespace text
