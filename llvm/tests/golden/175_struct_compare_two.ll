%Point = type { i64, i64 }
define i64 @main() {
  %v1 = alloca %Point
  %v4 = alloca %Point
  %v2 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  store i64 3, ptr %v2
  %v3 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 1
  store i64 0, ptr %v3
  %v5 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 0
  store i64 3, ptr %v5
  %v6 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 1
  store i64 9, ptr %v6
  %v7 = getelementptr inbounds %Point, ptr %v1, i32 0, i32 0
  %v8 = load i64, ptr %v7
  %v9 = getelementptr inbounds %Point, ptr %v4, i32 0, i32 0
  %v10 = load i64, ptr %v9
  %v11 = icmp eq i64 %v8, %v10
  %v12 = zext i1 %v11 to i64
  %v13 = icmp ne i64 %v12, 0
  br i1 %v13, label %then1, label %else2
then1:
  ret i64 1
else2:
  ret i64 0
merge3:
  unreachable
}
