define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  store i64 7, ptr %v1
  store i64 7, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = mul i64 %v3, %v4
  ret i64 %v5
}
