define i64 @main() {
  %v1 = alloca i64
  %v3 = alloca i64
  store i64 3, ptr %v1
  %v2 = load i64, ptr %v1
  store i64 %v2, ptr %v3
  %v4 = load i64, ptr %v3
  ret i64 %v4
}
