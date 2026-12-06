%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 4, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 3, ptr %v3
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v5 = load i64, ptr %v4
  %v6 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v7 = load i64, ptr %v6
  %v8 = add i64 %v5, %v7
  ret i64 %v8
}
