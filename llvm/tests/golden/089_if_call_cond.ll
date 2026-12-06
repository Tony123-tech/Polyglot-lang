define i64 @two() {
  ret i64 2
}
define i64 @main() {
  %v1 = call i64 @two()
  %v2 = icmp eq i64 %v1, 2
  %v3 = zext i1 %v2 to i64
  %v4 = icmp ne i64 %v3, 0
  br i1 %v4, label %then1, label %else2
then1:
  ret i64 62
else2:
  br label %merge3
merge3:
  ret i64 0
}
