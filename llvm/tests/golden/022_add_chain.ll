define i64 @main() {
  %v1 = add i64 1, 2
  %v2 = add i64 %v1, 3
  %v3 = add i64 %v2, 4
  ret i64 %v3
}
