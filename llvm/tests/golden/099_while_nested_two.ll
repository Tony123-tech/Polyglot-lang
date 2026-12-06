define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  %v7 = alloca i64
  store i64 0, ptr %v1
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v1
  %v4 = icmp slt i64 %v3, 3
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  store i64 0, ptr %v7
  br label %while.cond4
while.cond4:
  %v8 = load i64, ptr %v7
  %v9 = icmp slt i64 %v8, 2
  %v10 = zext i1 %v9 to i64
  %v11 = icmp ne i64 %v10, 0
  br i1 %v11, label %while.body5, label %while.end6
while.body5:
  %v12 = load i64, ptr %v2
  %v13 = add i64 %v12, 1
  store i64 %v13, ptr %v2
  %v14 = load i64, ptr %v7
  %v15 = add i64 %v14, 1
  store i64 %v15, ptr %v7
  br label %while.cond4
while.end6:
  %v16 = load i64, ptr %v1
  %v17 = add i64 %v16, 1
  store i64 %v17, ptr %v1
  br label %while.cond1
while.end3:
  %v18 = load i64, ptr %v2
  ret i64 %v18
}
