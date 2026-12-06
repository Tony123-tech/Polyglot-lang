define i64 @total() {
  %v1 = alloca i64
  %v2 = alloca i64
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
  %v7 = load i64, ptr %v1
  %v8 = load i64, ptr %v2
  %v9 = add i64 %v7, %v8
  store i64 %v9, ptr %v1
  %v10 = load i64, ptr %v2
  %v11 = add i64 %v10, 1
  store i64 %v11, ptr %v2
  br label %while.cond1
while.end3:
  %v12 = load i64, ptr %v1
  ret i64 %v12
}
define i64 @main() {
  %v1 = call i64 @total()
  ret i64 %v1
}
