define i64 @main() {
  %v2 = alloca i64
  %v1 = icmp ne i64 1, 0
  br i1 %v1, label %then1, label %else2
then1:
  store i64 9, ptr %v2
  %v3 = load i64, ptr %v2
  ret i64 %v3
else2:
  br label %merge3
merge3:
  ret i64 0
}
