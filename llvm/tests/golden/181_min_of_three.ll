define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  %v3 = alloca i64
  %v5 = alloca i64
  store i64 7, ptr %v1
  store i64 2, ptr %v2
  store i64 5, ptr %v3
  %v4 = load i64, ptr %v1
  store i64 %v4, ptr %v5
  %v6 = load i64, ptr %v2
  %v7 = load i64, ptr %v5
  %v8 = icmp slt i64 %v6, %v7
  %v9 = zext i1 %v8 to i64
  %v10 = icmp ne i64 %v9, 0
  br i1 %v10, label %then1, label %else2
then1:
  %v11 = load i64, ptr %v2
  store i64 %v11, ptr %v5
  br label %merge3
else2:
  br label %merge3
merge3:
  %v12 = load i64, ptr %v3
  %v13 = load i64, ptr %v5
  %v14 = icmp slt i64 %v12, %v13
  %v15 = zext i1 %v14 to i64
  %v16 = icmp ne i64 %v15, 0
  br i1 %v16, label %then4, label %else5
then4:
  %v17 = load i64, ptr %v3
  store i64 %v17, ptr %v5
  br label %merge6
else5:
  br label %merge6
merge6:
  %v18 = load i64, ptr %v5
  ret i64 %v18
}
