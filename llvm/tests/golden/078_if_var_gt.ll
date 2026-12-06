define i64 @main() {
  %v1 = alloca i64
  store i64 10, ptr %v1
  %v2 = load i64, ptr %v1
  %v3 = icmp sgt i64 %v2, 5
  %v4 = zext i1 %v3 to i64
  %v5 = icmp ne i64 %v4, 0
  br i1 %v5, label %then1, label %else2
then1:
  ret i64 55
else2:
  br label %merge3
merge3:
  ret i64 0
}
