define i64 @main() {
  %v1 = alloca i64
  store i64 1, ptr %v1
  %v2 = alloca i64
  store i64 2, ptr %v2
  %v3 = alloca i64
  store i64 3, ptr %v3
  %v4 = load i64, ptr %v2
  store i64 %v4, ptr %v1
  %v5 = load i64, ptr %v3
  store i64 %v5, ptr %v2
  %v6 = load i64, ptr %v1
  %v7 = load i64, ptr %v2
  %v8 = add i64 %v6, %v7
  %v9 = load i64, ptr %v3
  %v10 = add i64 %v8, %v9
  ret i64 %v10
}
