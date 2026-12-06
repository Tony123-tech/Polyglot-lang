%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v4 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 1, ptr %v3
  %v5 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 0
  store i64 5, ptr %v5
  %v6 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 1
  store i64 5, ptr %v6
  %v7 = load %Point, ptr %v4
  store %Point %v7, ptr %v1
  %v8 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v9 = load i64, ptr %v8
  %v10 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v9, %v11
  ret i64 %v12
}
