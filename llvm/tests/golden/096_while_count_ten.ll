define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  br label %while.cond1
while.cond1:
  %v2 = load i64, ptr %v1
  %v3 = icmp slt i64 %v2, 10
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %while.body2, label %while.end3
while.body2:
  %v6 = load i64, ptr %v1
  %v7 = add i64 %v6, 1
  store i64 %v7, ptr %v1
  br label %while.cond1
while.end3:
  %v8 = load i64, ptr %v1
  ret i64 %v8
}
