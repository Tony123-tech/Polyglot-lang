%Point = type { i64, i64 }
define i64 @clobber(%Point %arg0) {
  %v1 = alloca %Point
  store %Point %arg0, ptr %v1
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 100, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v4 = load i64, ptr %v3
  ret i64 %v4
}
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 2, ptr %v3
  %v4 = load %Point, ptr %v1
  %v5 = call i64 @clobber(%Point %v4)
  %v6 = alloca i64
  store i64 %v5, ptr %v6
  %v7 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v8 = load i64, ptr %v7
  ret i64 %v8
}
