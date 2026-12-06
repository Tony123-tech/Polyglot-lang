define i64 @main() {
  %v1 = alloca i64
  %v3 = alloca i64
  %v5 = alloca i64
  store i64 1, ptr %v1
  %v2 = icmp ne i64 1, 0
  br i1 %v2, label %then1, label %else2
then1:
  store i64 2, ptr %v3
  %v4 = icmp ne i64 1, 0
  br i1 %v4, label %then4, label %else5
then4:
  store i64 3, ptr %v5
  br label %merge6
else5:
  br label %merge6
merge6:
  br label %merge3
else2:
  br label %merge3
merge3:
  %v6 = load i64, ptr %v1
  ret i64 %v6
}
