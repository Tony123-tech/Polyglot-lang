define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  store i64 0, ptr %v1
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v2
  %v4 = icmp slt i64 %v3, 6
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  %v7 = load i64, ptr %v2
  %v8 = icmp slt i64 %v7, 3
  %v9 = zext i1 %v8 to i64
  %v10 = icmp ne i64 %v9, 0
  br i1 %v10, label %then4, label %else5
then4:
  %v11 = load i64, ptr %v1
  %v12 = add i64 %v11, 1
  store i64 %v12, ptr %v1
  br label %merge6
else5:
  %v13 = load i64, ptr %v1
  %v14 = add i64 %v13, 10
  store i64 %v14, ptr %v1
  br label %merge6
merge6:
  %v15 = load i64, ptr %v2
  %v16 = add i64 %v15, 1
  store i64 %v16, ptr %v2
  br label %while.cond1
while.end3:
  %v17 = load i64, ptr %v1
  ret i64 %v17
}
