define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  store i64 1, ptr %v1
  store i64 1, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = icmp eq i64 %v3, 1
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %then1, label %else2
then1:
  %v7 = load i64, ptr %v2
  %v8 = icmp eq i64 %v7, 1
  %v9 = zext i1 %v8 to i64
  %v10 = icmp ne i64 %v9, 0
  br i1 %v10, label %then4, label %else5
then4:
  %v11 = load i64, ptr %v1
  %v12 = load i64, ptr %v2
  %v13 = add i64 %v11, %v12
  %v14 = icmp eq i64 %v13, 2
  %v15 = zext i1 %v14 to i64
  %v16 = icmp ne i64 %v15, 0
  br i1 %v16, label %then7, label %else8
then7:
  ret i64 23
else8:
  br label %merge9
merge9:
  br label %merge6
else5:
  br label %merge6
merge6:
  br label %merge3
else2:
  br label %merge3
merge3:
  ret i64 0
}
