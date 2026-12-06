define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = icmp ne i64 1, 0
  br i1 %v2, label %then1, label %else2
then1:
  store i64 1, ptr %v1
  br label %merge3
else2:
  store i64 2, ptr %v1
  br label %merge3
merge3:
  %v3 = load i64, ptr %v1
  ret i64 %v3
}
