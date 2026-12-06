define i64 @add5(i64 %arg0, i64 %arg1, i64 %arg2, i64 %arg3, i64 %arg4) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = alloca i64
  store i64 %arg2, ptr %v3
  %v4 = alloca i64
  store i64 %arg3, ptr %v4
  %v5 = alloca i64
  store i64 %arg4, ptr %v5
  %v6 = load i64, ptr %v1
  %v7 = load i64, ptr %v2
  %v8 = add i64 %v6, %v7
  %v9 = load i64, ptr %v3
  %v10 = add i64 %v8, %v9
  %v11 = load i64, ptr %v4
  %v12 = add i64 %v10, %v11
  %v13 = load i64, ptr %v5
  %v14 = add i64 %v12, %v13
  ret i64 %v14
}
define i64 @main() {
  %v1 = call i64 @add5(i64 1, i64 2, i64 3, i64 4, i64 5)
  ret i64 %v1
}
