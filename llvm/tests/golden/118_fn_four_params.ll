define i64 @add4(i64 %arg0, i64 %arg1, i64 %arg2, i64 %arg3) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = alloca i64
  store i64 %arg2, ptr %v3
  %v4 = alloca i64
  store i64 %arg3, ptr %v4
  %v5 = load i64, ptr %v1
  %v6 = load i64, ptr %v2
  %v7 = add i64 %v5, %v6
  %v8 = load i64, ptr %v3
  %v9 = add i64 %v7, %v8
  %v10 = load i64, ptr %v4
  %v11 = add i64 %v9, %v10
  ret i64 %v11
}
define i64 @main() {
  %v1 = call i64 @add4(i64 1, i64 2, i64 3, i64 4)
  ret i64 %v1
}
