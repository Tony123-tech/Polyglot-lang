%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 5, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v4 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v5 = load i64, ptr %v4
  %v6 = icmp eq i64 %v5, 5
  %v7 = zext i1 %v6 to i64
  %v8 = icmp ne i64 %v7, 0
  br i1 %v8, label %then1, label %else2
then1:
  ret i64 5
else2:
  br label %merge3
merge3:
  ret i64 0
}
