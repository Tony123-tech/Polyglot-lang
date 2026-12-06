define i64 @less(i64 %arg0, i64 %arg1) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = alloca i64
  store i64 %arg1, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = icmp slt i64 %v3, %v4
  %v6 = zext i1 %v5 to i64
  ret i64 %v6
}
define i64 @main() {
  %v1 = call i64 @less(i64 1, i64 2)
  ret i64 %v1
}
