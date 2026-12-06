%Point = type { i64, i64 }
define i64 @pass(%Point %arg0) {
  %v1 = alloca %Point
  store %Point %arg0, ptr %v1
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v3 = load i64, ptr %v2
  ret i64 %v3
}
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 7, ptr %v3
  %v4 = load %Point, ptr %v1
  %v5 = call i64 @pass(%Point %v4)
  ret i64 %v5
}
