define i64 @main() {
  %v1 = mul i64 3, 3
  %v2 = mul i64 %v1, 3
  ret i64 %v2
}
