define i64 @main() {
  %v1 = alloca i64
  %v5 = alloca i64
  store i64 1, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 9
  store i64 %v3, ptr %v1
  %v4 = load i64, ptr %v1
  store i64 %v4, ptr %v5
  %v6 = load i64, ptr %v5
  ret i64 %v6
}
