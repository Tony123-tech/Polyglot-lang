define i64 @add(i64 %arg0, i64 %arg1) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = add i64 %v3, %v4
  ret i64 %v5
}
define i64 @main() {
  %v1 = call i64 @add(i64 3, i64 4)
  ret i64 %v1
}
