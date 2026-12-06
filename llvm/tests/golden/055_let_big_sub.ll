define i64 @main() {
  %v1 = alloca i64
  store i64 100, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = sub i64 %v2, 58
  ret i64 %v3
}
