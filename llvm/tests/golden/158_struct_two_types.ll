%A = type { i64 }
%B = type { i64 }
define i64 @main() {
  %v1 = alloca %A
  %v2 = getelementptr inbounds %A, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = alloca %B
  %v4 = getelementptr inbounds %B, ptr %v3, i32 0, i32 0
  store i64 2, ptr %v4
  %v5 = getelementptr inbounds %A, ptr %v1, i32 0, i32 0
  %v6 = load i64, ptr %v5
  %v7 = getelementptr inbounds %B, ptr %v3, i32 0, i32 0
  %v8 = load i64, ptr %v7
  %v9 = add i64 %v6, %v8
  ret i64 %v9
}
