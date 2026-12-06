define i64 @nine() {
  ret i64 9
}
define i64 @main() {
  %v1 = call i64 @nine()
  %v2 = alloca i64
  store i64 %v1, ptr %v2
  %v3 = load i64, ptr %v2
  ret i64 %v3
}
