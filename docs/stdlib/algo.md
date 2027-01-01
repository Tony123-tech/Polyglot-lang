# std:algo

std:algo — sorting, searching, and small sequence helpers.

All functions are pure: they take a vector, work on a clone, and return a
new vector. Callers keep ownership of their input.

Sorted-input precondition: binary_search and binary_search_checked require
the input vector to be sorted (use is_sorted to verify). binary_search_checked
returns None if the vector is not sorted.

Type rationale: linear_search returns Option<usize> (unsigned index);
find_index returns Option<i64> (signed index with -1-style fallback semantics).
Prefer linear_search for new code; find_index is retained for backward compatibility.

Sorted unique elements: duplicates are removed exactly, not collapsed.
unique sorts then deduplicates. Preserves exact deduplication semantics.

chunk_sum trailing remainder: the final (shortest) chunk matches Vec::chunks
behavior — fewer elements than `size` are returned at the end.

sum i64 overflow: wraps on overflow. sum_checked uses checked_add and returns
None if overflow occurs.

Edge cases:
- max_value/min_value/median_f64/variance_f64/mode_value/max_subarray_sum on empty vector returns None
- all_equal on vector with < 2 elements returns true
- count_occurrences counts every match linearly
- product_checked on empty vector returns Some(1), None on i64 overflow
- kth_smallest returns None when k >= values.len()

rotate_left/k % len: modulo wrapping ensures large k stays in range.

==========================================================================
bubble_sort — stable O(n²) sort, outer bound n-1
==========================================================================

## Public API

- `bubble_sort` (fn)
- `insertion_sort` (fn)
- `selection_sort` (fn)
- `binary_search` (fn)
- `binary_search_checked` (fn)
- `linear_search` (fn)
- `find_index` (fn)
- `is_sorted` (fn)
- `sum` (fn)
- `sum_checked` (fn)
- `max_value` (fn)
- `min_value` (fn)
- `reverse_values` (fn)
- `unique` (fn)
- `count_occurrences` (fn)
- `chunk_sum` (fn)
- `running_max` (fn)
- `all_equal` (fn)
- `rotate_left` (fn)
- `rotate_right` (fn)
- `zip_sum` (fn)
- `merge_sorted` (fn)
- `lower_bound` (fn)
- `upper_bound` (fn)
- `take_values` (fn)
- `drop_values` (fn)
- `mean_f64` (fn)
- `count_even` (fn)
- `sum_squares` (fn)
- `sum_squares_checked` (fn)
- `partition` (fn)
- `dedup_preserve` (fn)
- `index_of_max` (fn)
- `index_of_min` (fn)
- `sort` (fn)
- `median_f64` (fn)
- `variance_f64` (fn)
- `mode_value` (fn)
- `kth_smallest` (fn)
- `max_subarray_sum` (fn)
- `product_checked` (fn)
- `clamp_values` (fn)
- `intersect_sorted` (fn)
- `difference_preserved` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
