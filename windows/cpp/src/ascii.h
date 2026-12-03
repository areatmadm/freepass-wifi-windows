// ASCII-only character classes. The page readers use them for \w, \s and case folding.
#pragma once
#include <cstddef>
#include <cstring>
#include <string_view>

namespace ascii {

inline bool is_word(unsigned char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'; }
inline bool is_space(unsigned char c) { return c == ' ' || (c >= 9 && c <= 13); }
inline unsigned char lower(unsigned char c) { return (c >= 'A' && c <= 'Z') ? static_cast<unsigned char>(c + 32) : c; }

}  // namespace ascii
