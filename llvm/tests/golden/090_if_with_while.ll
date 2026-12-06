define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = icmp ne i64 1, 0
  br i1 %v2, label %then1, label %else2
then1:
  %v3 = alloca i64
  store i64 0, ptr %v3
  br label %while.cond4
while.cond4:
  %v4 = load i64, ptr %v3
  %v5 = icmp slt i64 %v4, 3
  %v6 = zext i1 %v5 to i64
  %v7 = icmp ne i64 %v6, 0
  br i1 %v7, label %while.body5, label %while.end6
while.body5:
  %v8 = load i64, ptr %v1
  %v9 = add i64 %v8, 2
  store i64 %v9, ptr %v1
  %v10 = load i64, ptr %v3
  %v11 = add i64 %v10, 1
  store i64 %v11, ptr %v3
  br label %while.cond4
while.end6:
  br label %merge3
else2:
  br label %merge3
merge3:
  %v12 = load i64, ptr %v1
  ret i64 %v12
}
