define i64 @main() {
  %v2 = alloca i64
  %v1 = icmp ne i64 1, 0
  br i1 %v1, label %then1, label %else2
then1:
  store i64 5, ptr %v2
  %v3 = icmp ne i64 1, 0
  br i1 %v3, label %then4, label %else5
then4:
  %v4 = load i64, ptr %v2
  ret i64 %v4
else5:
  br label %merge6
merge6:
  br label %merge3
else2:
  br label %merge3
merge3:
  ret i64 0
}
