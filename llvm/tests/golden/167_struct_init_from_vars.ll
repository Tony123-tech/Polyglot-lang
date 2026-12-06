%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  %v3 = alloca %Point
  store i64 3, ptr %v1
  store i64 4, ptr %v2
  %v4 = load i64, ptr %v1
  %v5 = getelementptr inbounds %Point, ptr %v3, i32 0, i32 0
  store i64 %v4, ptr %v5
  %v6 = load i64, ptr %v2
  %v7 = getelementptr inbounds %Point, ptr %v3, i32 0, i32 1
  store i64 %v6, ptr %v7
  %v8 = getelementptr inbounds %Point, ptr %v3, i32 0, i32 0
  %v9 = load i64, ptr %v8
  %v10 = getelementptr inbounds %Point, ptr %v3, i32 0, i32 1
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v9, %v11
  ret i64 %v12
}
