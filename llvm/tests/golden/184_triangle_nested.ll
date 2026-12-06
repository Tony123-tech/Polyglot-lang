define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  %v7 = alloca i64
  store i64 0, ptr %v1
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v2
  %v4 = icmp slt i64 %v3, 5
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  store i64 0, ptr %v7
  br label %while.cond4
while.cond4:
  %v8 = load i64, ptr %v7
  %v9 = load i64, ptr %v2
  %v10 = icmp sle i64 %v8, %v9
  %v11 = zext i1 %v10 to i64
  %v12 = icmp ne i64 %v11, 0
  br i1 %v12, label %while.body5, label %while.end6
while.body5:
  %v13 = load i64, ptr %v1
  %v14 = add i64 %v13, 1
  store i64 %v14, ptr %v1
  %v15 = load i64, ptr %v7
  %v16 = add i64 %v15, 1
  store i64 %v16, ptr %v7
  br label %while.cond4
while.end6:
  %v17 = load i64, ptr %v2
  %v18 = add i64 %v17, 1
  store i64 %v18, ptr %v2
  br label %while.cond1
while.end3:
  %v19 = load i64, ptr %v1
  ret i64 %v19
}
