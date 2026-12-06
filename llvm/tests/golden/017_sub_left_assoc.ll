define i64 @main() {
  %v1 = sub i64 100, 10
  %v2 = sub i64 %v1, 10
  ret i64 %v2
}
