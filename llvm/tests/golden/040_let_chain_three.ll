define i64 @main() {
  %v1 = alloca i64
  %v4 = alloca i64
  %v7 = alloca i64
  store i64 2, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 2
  store i64 %v3, ptr %v4
  %v5 = load i64, ptr %v4
  %v6 = mul i64 %v5, 2
  store i64 %v6, ptr %v7
  %v8 = load i64, ptr %v7
  ret i64 %v8
}
