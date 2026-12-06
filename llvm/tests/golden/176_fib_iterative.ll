define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = alloca i64
  store i64 1, ptr %v2
  %v3 = alloca i64
  store i64 0, ptr %v3
  br label %while.cond1
while.cond1:
  %v4 = load i64, ptr %v3
  %v5 = icmp slt i64 %v4, 10
  %v6 = zext i1 %v5 to i64
  %v7 = icmp ne i64 %v6, 0
  br i1 %v7, label %while.body2, label %while.end3
while.body2:
  %v8 = load i64, ptr %v1
  %v9 = load i64, ptr %v2
  %v10 = add i64 %v8, %v9
  %v11 = alloca i64
  store i64 %v10, ptr %v11
  %v12 = load i64, ptr %v2
  store i64 %v12, ptr %v1
  %v13 = load i64, ptr %v11
  store i64 %v13, ptr %v2
  %v14 = load i64, ptr %v3
  %v15 = add i64 %v14, 1
  store i64 %v15, ptr %v3
  br label %while.cond1
while.end3:
  %v16 = load i64, ptr %v1
  ret i64 %v16
}
