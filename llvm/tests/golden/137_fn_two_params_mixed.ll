define i64 @mix(i64 %arg0, i64 %arg1) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = mul i64 %v3, 2
  %v5 = load i64, ptr %v2
  %v6 = add i64 %v4, %v5
  ret i64 %v6
}
define i64 @main() {
  %v1 = call i64 @mix(i64 3, i64 3)
  ret i64 %v1
}
