define i64 @add3(i64 %arg0, i64 %arg1, i64 %arg2) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = alloca i64
  store i64 %arg2, ptr %v3
  %v4 = load i64, ptr %v1
  %v5 = load i64, ptr %v2
  %v6 = add i64 %v4, %v5
  %v7 = load i64, ptr %v3
  %v8 = add i64 %v6, %v7
  ret i64 %v8
}
define i64 @main() {
  %v1 = call i64 @add3(i64 1, i64 2, i64 3)
  ret i64 %v1
}
