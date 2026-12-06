define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = alloca i64
  store i64 5, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = icmp slt i64 %v3, %v4
  %v6 = zext i1 %v5 to i64
  %v7 = icmp ne i64 %v6, 0
  br i1 %v7, label %while.body2, label %while.end3
while.body2:
  %v8 = load i64, ptr %v1
  %v9 = add i64 %v8, 1
  store i64 %v9, ptr %v1
  br label %while.cond1
while.end3:
  %v10 = load i64, ptr %v1
  ret i64 %v10
}
