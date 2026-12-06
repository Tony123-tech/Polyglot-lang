%Point = type { i64, i64 }
define i64 @take(%Point %arg0) {
  %v1 = alloca %Point
  store %Point %arg0, ptr %v1
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v3 = load i64, ptr %v2
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v5 = load i64, ptr %v4
  %v6 = add i64 %v3, %v5
  ret i64 %v6
}
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 3, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 4, ptr %v3
  %v4 = load %Point, ptr %v1
  %v5 = call i64 @take(%Point %v4)
  ret i64 %v5
}
