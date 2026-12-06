define i64 @main() {
  %v1 = sdiv i64 100, 5
  %v2 = sdiv i64 %v1, 2
  ret i64 %v2
}
