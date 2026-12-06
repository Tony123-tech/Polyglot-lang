define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  store i64 %v3, ptr %v1
  %v4 = load i64, ptr %v1
  %v5 = add i64 %v4, 1
  store i64 %v5, ptr %v1
  %v6 = load i64, ptr %v1
  %v7 = add i64 %v6, 1
  store i64 %v7, ptr %v1
  %v8 = load i64, ptr %v1
  %v9 = add i64 %v8, 1
  store i64 %v9, ptr %v1
  %v10 = load i64, ptr %v1
  %v11 = add i64 %v10, 1
  store i64 %v11, ptr %v1
  %v12 = load i64, ptr %v1
  ret i64 %v12
}
