%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 0, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v4 = alloca i64
  store i64 0, ptr %v4
  br label %while.cond1
while.cond1:
  %v5 = load i64, ptr %v4
  %v6 = icmp slt i64 %v5, 4
  %v7 = zext i1 %v6 to i64
  %v8 = icmp ne i64 %v7, 0
  br i1 %v8, label %while.body2, label %while.end3
while.body2:
  %v9 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v10 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v11 = load i64, ptr %v10
  %v12 = load i64, ptr %v4
  %v13 = add i64 %v11, %v12
  store i64 %v13, ptr %v9
  %v14 = load i64, ptr %v4
  %v15 = add i64 %v14, 1
  store i64 %v15, ptr %v4
  br label %while.cond1
while.end3:
  %v16 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v17 = load i64, ptr %v16
  ret i64 %v17
}
