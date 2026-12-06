%A = type { i64 }
%B = type { %A, i64 }
define i64 @main() {
  %v1 = alloca %B
  %v2 = alloca %A
  %v3 = getelementptr inbounds %A, ptr %v2, i32 0, i32 0
  store i64 3, ptr %v3
  %v4 = load %A, ptr %v2
  %v5 = getelementptr inbounds %B, ptr %v1, i32 0, i32 0
  store %A %v4, ptr %v5
  %v6 = getelementptr inbounds %B, ptr %v1, i32 0, i32 1
  store i64 4, ptr %v6
  %v7 = getelementptr inbounds %B, ptr %v1, i32 0, i32 0
  %v8 = getelementptr inbounds %A, ptr %v7, i32 0, i32 0
  %v9 = load i64, ptr %v8
  %v10 = getelementptr inbounds %B, ptr %v1, i32 0, i32 1
  %v11 = load i64, ptr %v10
  %v12 = add i64 %v9, %v11
  ret i64 %v12
}
