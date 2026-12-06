define i64 @main() {
  %v3 = alloca i64
  %v1 = add i64 2, 2
  %v2 = mul i64 %v1, 3
  store i64 %v2, ptr %v3
  %v4 = load i64, ptr %v3
  ret i64 %v4
}
