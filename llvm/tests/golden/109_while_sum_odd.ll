define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = alloca i64
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v2
  %v4 = icmp slt i64 %v3, 10
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  %v7 = load i64, ptr %v2
  %v8 = sdiv i64 %v7, 2
  %v9 = mul i64 %v8, 2
  %v10 = load i64, ptr %v2
  %v11 = icmp ne i64 %v9, %v10
  %v12 = zext i1 %v11 to i64
  %v13 = icmp ne i64 %v12, 0
  br i1 %v13, label %then4, label %else5
then4:
  %v14 = load i64, ptr %v1
  %v15 = load i64, ptr %v2
  %v16 = add i64 %v14, %v15
  store i64 %v16, ptr %v1
  br label %merge6
else5:
  br label %merge6
merge6:
  %v17 = load i64, ptr %v2
  %v18 = add i64 %v17, 1
  store i64 %v18, ptr %v2
  br label %while.cond1
while.end3:
  %v19 = load i64, ptr %v1
  ret i64 %v19
}
