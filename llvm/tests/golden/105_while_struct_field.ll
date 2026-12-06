%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 0, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  br label %while.cond1
while.cond1:
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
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
  br label %while.cond1
while.end3:
  %v13 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v14 = load i64, ptr %v13
  %v15 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  %v16 = load i64, ptr %v15
  %v17 = add i64 %v14, %v16
  ret i64 %v17
}
