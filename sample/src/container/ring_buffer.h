#pragma once

#include <array>
#include <cstddef>

#include "core/types.h"

namespace container {

// 헤더만으로 구현한 템플릿이다. 짝이 되는 cpp 파일이 없다.
template <typename T, std::size_t N = 4>
class RingBuffer {
 public:
  void push(const T& value) {
    data_[(head_ + size_) % N] = value;
    if (size_ < N) {
      ++size_;
    } else {
      head_ = (head_ + 1) % N;
    }
  }

  const T& front() const { return data_[head_]; }
  std::size_t size() const { return size_; }

 private:
  std::array<T, N> data_{};
  std::size_t head_ = 0;
  std::size_t size_ = 0;
};

}  // namespace container
