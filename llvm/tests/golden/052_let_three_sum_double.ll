define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  %v6 = alloca i64
  store i64 1, ptr %v1
  store i64 2, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = add i64 %v3, %v4
  store i64 %v5, ptr %v6
  %v7 = load i64, ptr %v6
  %v8 = mul i64 %v7, 2
  ret i64 %v8
}
