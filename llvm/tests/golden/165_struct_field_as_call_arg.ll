%Point = type { i64, i64 }
define i64 @inc(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  ret i64 %v3
}
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 4, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v5 = load i64, ptr %v4
  %v6 = call i64 @inc(i64 %v5)
  ret i64 %v6
}
