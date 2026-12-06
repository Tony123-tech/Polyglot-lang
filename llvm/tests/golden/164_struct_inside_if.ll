%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 0, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v4 = icmp ne i64 1, 0
  br i1 %v4, label %then1, label %else2
then1:
  %v5 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 5, ptr %v5
  br label %merge3
else2:
  br label %merge3
merge3:
  %v6 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v7 = load i64, ptr %v6
  ret i64 %v7
}
