define i64 @main() {
  %v1 = alloca i64
  store i64 3, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = load i64, ptr %v1
  %v4 = mul i64 %v2, %v3
  store i64 %v4, ptr %v1
  %v5 = load i64, ptr %v1
  ret i64 %v5
}
