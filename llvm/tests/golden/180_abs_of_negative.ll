define i64 @main() {
  %v1 = sub i64 3, 10
  %v2 = alloca i64
  store i64 %v1, ptr %v2
  %v3 = load i64, ptr %v2
  %v4 = icmp slt i64 %v3, 0
  %v5 = zext i1 %v4 to i64
  %v6 = icmp ne i64 %v5, 0
  br i1 %v6, label %then1, label %else2
then1:
  %v7 = load i64, ptr %v2
  %v8 = sub i64 0, %v7
  ret i64 %v8
else2:
  br label %merge3
merge3:
  %v9 = load i64, ptr %v2
  ret i64 %v9
}
