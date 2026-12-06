%Quad = type { i64, i64, i64, i64 }
define i64 @main() {
  %v1 = alloca %Quad
  %v2 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 0
  store i64 1, ptr %v2
  %v3 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 1
  store i64 2, ptr %v3
  %v4 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 2
  store i64 3, ptr %v4
  %v5 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 3
  store i64 4, ptr %v5
  %v6 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 0
  %v7 = load i64, ptr %v6
  %v8 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 1
  %v9 = load i64, ptr %v8
  %v10 = add i64 %v7, %v9
  %v11 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 2
  %v12 = load i64, ptr %v11
  %v13 = add i64 %v10, %v12
  %v14 = getelementptr inbounds %Quad, ptr %v1, i32 0, i32 3
  %v15 = load i64, ptr %v14
  %v16 = add i64 %v13, %v15
  ret i64 %v16
}
