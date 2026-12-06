%Point = type { i64, i64 }
define i64 @five() {
  ret i64 5
}
define i64 @main() {
  %v1 = alloca %Point
  %v2 = call i64 @five()
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 %v2, ptr %v3
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 1, ptr %v4
  %v5 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v6 = load i64, ptr %v5
  %v7 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v8 = load i64, ptr %v7
  %v9 = add i64 %v6, %v8
  ret i64 %v9
}
