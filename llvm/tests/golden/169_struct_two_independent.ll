%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v4 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 2, ptr %v3
  %v5 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 0
  store i64 10, ptr %v5
  %v6 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 1
  store i64 20, ptr %v6
  %v7 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v8 = load i64, ptr %v7
  %v9 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 1
  %v10 = load i64, ptr %v9
  %v11 = add i64 %v8, %v10
  ret i64 %v11
}
