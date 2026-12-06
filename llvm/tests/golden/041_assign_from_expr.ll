define i64 @main() {
  %v1 = alloca i64
  store i64 5, ptr %v1
  %v2 = alloca i64
  store i64 1, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = mul i64 %v3, 2
  store i64 %v4, ptr %v2
  %v5 = load i64, ptr %v2
  ret i64 %v5
}
