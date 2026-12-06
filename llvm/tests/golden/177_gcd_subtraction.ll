define i64 @main() {
  %v1 = alloca i64
  store i64 48, ptr %v1
  %v2 = alloca i64
  store i64 18, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = icmp ne i64 %v3, %v4
  %v6 = zext i1 %v5 to i64
  %v7 = icmp ne i64 %v6, 0
  br i1 %v7, label %while.body2, label %while.end3
while.body2:
  %v8 = load i64, ptr %v1
  %v9 = load i64, ptr %v2
  %v10 = icmp sgt i64 %v8, %v9
  %v11 = zext i1 %v10 to i64
  %v12 = icmp ne i64 %v11, 0
  br i1 %v12, label %then4, label %else5
then4:
  %v13 = load i64, ptr %v1
  %v14 = load i64, ptr %v2
  %v15 = sub i64 %v13, %v14
  store i64 %v15, ptr %v1
  br label %merge6
else5:
  %v16 = load i64, ptr %v2
  %v17 = load i64, ptr %v1
  %v18 = sub i64 %v16, %v17
  store i64 %v18, ptr %v2
  br label %merge6
merge6:
  br label %while.cond1
while.end3:
  %v19 = load i64, ptr %v1
  ret i64 %v19
}
