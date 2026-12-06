define i64 @main() {
  %v1 = mul i64 4, 5
  %v2 = add i64 3, %v1
  %v3 = mul i64 2, %v2
  ret i64 %v3
}
