define i64 @main() {
  %v1 = icmp ne i64 0, 0
  br i1 %v1, label %then1, label %else2
then1:
  ret i64 99
else2:
  br label %merge3
merge3:
  ret i64 12
}
