%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 2, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v5 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v6 = load i64, ptr %v5
  %v7 = mul i64 %v6, 3
  store i64 %v7, ptr %v4
  %v8 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v9 = load i64, ptr %v8
  %v10 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v9, %v11
  ret i64 %v12
}
