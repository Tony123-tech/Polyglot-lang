define i64 @main() {
  %v1 = icmp ne i64 1, 0
  br i1 %v1, label %then1, label %else2
then1:
  ret i64 42
else2:
  br label %merge3
merge3:
  ret i64 0
}
