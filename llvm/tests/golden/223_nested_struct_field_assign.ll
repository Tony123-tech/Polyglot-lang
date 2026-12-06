%A = type { i64 }
%B = type { %A, i64 }
define i64 @main() {
  %v1 = alloca %B
  %v2 = alloca %A
  %v8 = alloca %A
  %v3 = getelementptr inbounds %A, ptr %v2, i32 0, i32 0
  store i64 3, ptr %v3
  %v4 = load %A, ptr %v2
  %v5 = getelementptr inbounds %B, ptr %v1, i32 0, i32 0
  store %A %v4, ptr %v5
  %v6 = getelementptr inbounds %B, ptr %v1, i32 0, i32 1
  store i64 4, ptr %v6
  %v7 = getelementptr inbounds %B, ptr %v1, i32 0, i32 0
  %v9 = getelementptr inbounds %A, ptr %v8, i32 0, i32 0
  store i64 9, ptr %v9
  %v10 = load %A, ptr %v8
  store %A %v10, ptr %v7
  %v11 = getelementptr inbounds %B, ptr %v1, i32 0, i32 0
  %v12 = getelementptr inbounds %A, ptr %v11, i32 0, i32 0
  %v13 = load i64, ptr %v12
  %v14 = getelementptr inbounds %B, ptr %v1, i32 0, i32 1
  %v15 = load i64, ptr %v14
  %v16 = add i64 %v13, %v15
  ret i64 %v16
}
