define i64 @main() {
  %v1 = add i64 2, 2
  %v2 = icmp eq i64 %v1, 4
  %v3 = zext i1 %v2 to i64
  %v4 = icmp ne i64 %v3, 0
  br i1 %v4, label %then1, label %else2
then1:
  ret i64 44
else2:
  br label %merge3
merge3:
  ret i64 0
}
