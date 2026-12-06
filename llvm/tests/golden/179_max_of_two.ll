define i64 @main() {
  %v1 = alloca i64
  %v2 = alloca i64
  store i64 4, ptr %v1
  store i64 9, ptr %v2
  %v3 = load i64, ptr %v1
  %v4 = load i64, ptr %v2
  %v5 = icmp sgt i64 %v3, %v4
  %v6 = zext i1 %v5 to i64
  %v7 = icmp ne i64 %v6, 0
  br i1 %v7, label %then1, label %else2
then1:
  %v8 = load i64, ptr %v1
  ret i64 %v8
else2:
  %v9 = load i64, ptr %v2
  ret i64 %v9
merge3:
  unreachable
}
