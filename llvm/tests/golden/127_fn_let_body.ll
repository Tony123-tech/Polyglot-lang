define i64 @twice() {
  %v1 = alloca i64
  store i64 3, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = mul i64 %v2, 2
  ret i64 %v3
}
define i64 @main() {
  %v1 = call i64 @twice()
  ret i64 %v1
}
