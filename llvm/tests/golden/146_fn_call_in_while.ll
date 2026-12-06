define i64 @bump(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = add i64 %v2, 1
  ret i64 %v3
}
define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = alloca i64
  store i64 0, ptr %v2
  br label %while.cond1
while.cond1:
  %v3 = load i64, ptr %v2
  %v4 = icmp slt i64 %v3, 3
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %while.body2, label %while.end3
while.body2:
  %v7 = load i64, ptr %v1
  %v8 = call i64 @bump(i64 %v7)
  store i64 %v8, ptr %v1
  %v9 = load i64, ptr %v2
  %v10 = add i64 %v9, 1
  store i64 %v10, ptr %v2
  br label %while.cond1
while.end3:
  %v11 = load i64, ptr %v1
  ret i64 %v11
}
