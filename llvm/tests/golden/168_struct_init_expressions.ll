%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = add i64 3, 1
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 %v2, ptr %v3
  %v4 = add i64 4, 3
  %v5 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 %v4, ptr %v5
  %v6 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v7 = load i64, ptr %v6
  %v8 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v9 = load i64, ptr %v8
  %v10 = add i64 %v7, %v9
  ret i64 %v10
}
