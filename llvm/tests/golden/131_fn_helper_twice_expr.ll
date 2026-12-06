define i64 @sq(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = load i64, ptr %v1
  %v4 = mul i64 %v2, %v3
  ret i64 %v4
}
define i64 @main() {
  %v1 = call i64 @sq(i64 2)
  %v2 = call i64 @sq(i64 3)
  %v3 = add i64 %v1, %v2
  ret i64 %v3
}
