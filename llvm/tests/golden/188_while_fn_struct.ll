%Point = type { i64, i64 }
define i64 @bump(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  ret i64 %v3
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
  %v12 = call i64 @bump(i64 %v11)
  store i64 %v12, ptr %v9
  %v13 = load i64, ptr %v4
  %v14 = add i64 %v13, 1
  store i64 %v14, ptr %v4
  br label %while.cond1
while.end3:
  %v15 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v16 = load i64, ptr %v15
  ret i64 %v16
}
