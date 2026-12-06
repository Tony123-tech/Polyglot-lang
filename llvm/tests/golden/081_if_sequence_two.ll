define i64 @main() {
  %v1 = alloca i64
  store i64 0, ptr %v1
  %v2 = icmp ne i64 1, 0
  br i1 %v2, label %then1, label %else2
then1:
  %v3 = load i64, ptr %v1
  %v4 = add i64 %v3, 3
  store i64 %v4, ptr %v1
  br label %merge3
else2:
  br label %merge3
merge3:
  %v5 = icmp ne i64 1, 0
  br i1 %v5, label %then4, label %else5
then4:
  %v6 = load i64, ptr %v1
  %v7 = add i64 %v6, 4
  store i64 %v7, ptr %v1
  br label %merge6
else5:
  br label %merge6
merge6:
  %v8 = load i64, ptr %v1
  ret i64 %v8
}
