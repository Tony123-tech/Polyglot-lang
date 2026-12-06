define i64 @inc2(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  store i64 %v3, ptr %v1
  %v4 = load i64, ptr %v1
  ret i64 %v4
}
define i64 @main() {
  %v1 = call i64 @inc2(i64 9)
  ret i64 %v1
}
