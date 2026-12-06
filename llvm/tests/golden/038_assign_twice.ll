define i64 @main() {
  %v1 = alloca i64
  store i64 1, ptr %v1
  store i64 2, ptr %v1
  store i64 7, ptr %v1
  %v2 = load i64, ptr %v1
  ret i64 %v2
}
