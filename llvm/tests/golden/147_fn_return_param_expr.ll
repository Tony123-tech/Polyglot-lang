define i64 @scale(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = mul i64 %v2, 3
  %v4 = load i64, ptr %v1
  %v5 = add i64 %v3, %v4
  ret i64 %v5
}
define i64 @main() {
  %v1 = call i64 @scale(i64 3)
  ret i64 %v1
}
