define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  store i64 1234, ptr %v1
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v1
  %v4 = icmp sgt i64 %v3, 0
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  %v7 = load i64, ptr %v2
  %v8 = load i64, ptr %v1
  %v9 = load i64, ptr %v1
  %v10 = sdiv i64 %v9, 10
  %v11 = mul i64 %v10, 10
  %v12 = sub i64 %v8, %v11
  %v13 = add i64 %v7, %v12
  store i64 %v13, ptr %v2
  %v14 = load i64, ptr %v1
  %v15 = sdiv i64 %v14, 10
  store i64 %v15, ptr %v1
  br label %while.cond1
while.end3:
  %v16 = load i64, ptr %v2
  ret i64 %v16
}
