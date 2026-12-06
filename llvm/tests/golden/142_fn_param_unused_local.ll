define i64 @four(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 4, ptr %v2
  %v3 = load i64, ptr %v2
  ret i64 %v3
}
define i64 @main() {
  %v1 = call i64 @four(i64 1)
  ret i64 %v1
}
