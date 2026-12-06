define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = alloca i64
  store i64 1, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v2
  %v4 = icmp sle i64 %v3, 4
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  %v7 = load i64, ptr %v1
  %v8 = load i64, ptr %v2
  %v9 = load i64, ptr %v2
  %v10 = mul i64 %v8, %v9
  %v11 = add i64 %v7, %v10
  store i64 %v11, ptr %v1
  %v12 = load i64, ptr %v2
  %v13 = add i64 %v12, 1
  store i64 %v13, ptr %v2
  br label %while.cond1
while.end3:
  %v14 = load i64, ptr %v1
  ret i64 %v14
}
