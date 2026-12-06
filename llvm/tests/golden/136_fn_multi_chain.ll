define i64 @f1(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  ret i64 %v3
}
define i64 @f2(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = call i64 @f1(i64 %v2)
  %v4 = add i64 %v3, 1
  ret i64 %v4
}
define i64 @f3(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = call i64 @f2(i64 %v2)
  %v4 = add i64 %v3, 1
  ret i64 %v4
}
define i64 @main() {
  %v1 = call i64 @f3(i64 1)
  ret i64 %v1
}
