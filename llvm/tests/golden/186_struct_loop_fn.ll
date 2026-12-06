%Point = type { i64, i64 }
define i64 @sum(%Point %arg0) {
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
  %v4 = alloca i64
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 0, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  store i64 0, ptr %v4
  br label %while.cond1
while.cond1:
  %v5 = load i64, ptr %v4
  %v6 = icmp slt i64 %v5, 3
  %v7 = zext i1 %v6 to i64
  %v8 = icmp ne i64 %v7, 0
  br i1 %v8, label %while.body2, label %while.end3
while.body2:
  %v9 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v10 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v11, 1
  store i64 %v12, ptr %v9
  %v13 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v14 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v15 = load i64, ptr %v14
  %v16 = add i64 %v15, 2
  store i64 %v16, ptr %v13
  %v17 = load i64, ptr %v4
  %v18 = add i64 %v17, 1
  store i64 %v18, ptr %v4
  br label %while.cond1
while.end3:
  %v19 = load %Point, ptr %v1
  %v20 = call i64 @sum(%Point %v19)
  ret i64 %v20
}
