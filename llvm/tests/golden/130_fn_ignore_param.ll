define i64 @const5(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  ret i64 5
}
define i64 @main() {
  %v1 = call i64 @const5(i64 99)
  ret i64 %v1
}
