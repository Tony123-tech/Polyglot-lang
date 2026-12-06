define i64 @first_over(i64 %arg0) {
  %v1 = alloca i64
  store i64 %arg0, ptr %v1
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
  %v8 = load i64, ptr %v1
  %v9 = icmp sgt i64 %v7, %v8
  %v10 = zext i1 %v9 to i64
  %v11 = icmp ne i64 %v10, 0
  br i1 %v11, label %then4, label %else5
then4:
  %v12 = load i64, ptr %v2
  ret i64 %v12
else5:
  br label %merge6
merge6:
  %v13 = load i64, ptr %v2
  %v14 = add i64 %v13, 1
  store i64 %v14, ptr %v2
  br label %while.cond1
while.end3:
  ret i64 0
}
define i64 @main() {
  %v1 = call i64 @first_over(i64 3)
  ret i64 %v1
}
