define i64 @main() {
  %v1 = alloca i64
  store i64 1, ptr %v1
  %v2 = alloca i64
  store i64 2, ptr %v2
  %v3 = load i64, ptr %v2
  store i64 %v3, ptr %v1
  store i64 3, ptr %v2
  %v4 = load i64, ptr %v1
  %v5 = load i64, ptr %v2
  %v6 = add i64 %v4, %v5
  ret i64 %v6
}
