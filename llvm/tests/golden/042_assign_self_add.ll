define i64 @main() {
  %v1 = alloca i64
  store i64 10, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 5
  store i64 %v3, ptr %v1
  %v4 = load i64, ptr %v1
  ret i64 %v4
}
