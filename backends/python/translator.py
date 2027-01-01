"""
Polyglot translator: Rust AST -> Python AST -> callable.

Pipeline:
    source -> Lexer -> Parser -> Program
    Program -> Translator -> Python ast.Module
    ast.Module -> compile() -> exec() -> namespace

Covers roadmap layer 3:

- literals, idents, paths
- unary, binary, assignment, compound assignment
- call, method call, field, index
- tuple, array, repeat array
- struct literal -> dataclass constructor call
- if expr -> IfExp / If statement
- match -> if/elif chain
- closure -> lambda
- range -> range() call
- cast -> runtime no-op
- macro: println!/print!/eprintln!/format!/vec! -> print/format/list
- let / return / break / continue
- fn -> FunctionDef / AsyncFunctionDef
- struct -> @dataclass ClassDef
- enum -> Enum ClassDef
- impl -> methods injected into the target ClassDef
- trait -> class with NotImplementedError stubs
- use / type alias -> skipped
- const / static -> module-level assignment

Assign / CompoundAssign are translated in statement position only.
In expression position they raise TranslateError (Rust semantics).
"""

from __future__ import annotations

import ast
import asyncio
import atexit
import builtins
import contextlib
import dataclasses
import heapq
import inspect
import itertools
import json
import math
import operator
import re
import struct
import sys
from collections.abc import Iterable
from functools import cmp_to_key, reduce
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import quote as _urllib_quote
from urllib.parse import unquote as _urllib_unquote

from backends.base import BackendBase
from backends.errors import (
    InvalidIntegerParseLiteralError,
    LiteralTypeError,
    TraitBoundError,
    TranslateError,
    check_host_call_arity,
    is_valid_i64_literal,
    literal_type_name,
    reject_pattern_macro,
    scalar_family_mismatch,
)
from backends.python.runtime import (
    HOST_TARGET_WIDTH,
    _gen_resume,
    _gen_send,
    _iflet_match,
    _iter_next,
    _UnionBase,
    btreemap_contains,
    btreemap_entry,
    btreemap_first_key_value,
    btreemap_get,
    btreemap_get_mut,
    btreemap_insert_with_prev,
    btreemap_is_empty,
    btreemap_iter,
    btreemap_keys,
    btreemap_len,
    btreemap_new,
    btreemap_pop_first,
    btreemap_range,
    btreemap_remove,
    btreemap_values,
    cast_i8,
    cast_i16,
    cast_i32,
    cast_i64,
    cast_i128,
    cast_isize,
    cast_u8,
    cast_u16,
    cast_u32,
    cast_u64,
    cast_u128,
    cast_usize,
    get_target_width,
    hashset_contains,
    hashset_get_mut,
    hashset_insert,
    hashset_is_empty,
    hashset_is_subset,
    hashset_iter,
    hashset_len,
    hashset_new,
    hashset_remove,
)
from backends.python.runtime import (
    _Option as _RuntimeOption,
)
from compiler.analysis.match_diagnostics import (
    missing_match_variants,
    warn_match_issues,
)
from compiler.analysis.monomorph import monomorphize
from compiler.analysis.struct_order import order_struct_declarations
from compiler.core.ast_nodes import (
    ArrayExpr,
    Assign,
    Await,
    Binary,
    Block,
    Break,
    Call,
    Cast,
    CatchBlock,
    Closure,
    CompoundAssign,
    ConstDecl,
    Continue,
    DeferStmt,
    EnumDecl,
    ErrDeferStmt,
    ExceptionDecl,
    Expr,
    ExprStmt,
    Field,
    FnDecl,
    FnParam,
    For,
    GuardCond,
    GuardLet,
    Ident,
    IfExpr,
    IfLet,
    ImplBlock,
    ImportDecl,
    Index,
    Item,
    ItemStmt,
    LetStmt,
    LitBool,
    LitChar,
    LitFloat,
    LitInt,
    LitStr,
    Loop,
    MacroCall,
    MatchExpr,
    MethodCall,
    MethodRef,
    ModDecl,
    OptChain,
    OptionNone,
    OptionSome,
    Paren,
    PatBinding,
    PatBox,
    PatConst,
    PatEnum,
    Path,
    PatIdent,
    PatLiteral,
    PatMacro,
    PatOr,
    PatPath,
    PatRange,
    PatRef,
    PatRest,
    PatSlice,
    PatStruct,
    Pattern,
    PatTuple,
    PatWildcard,
    Program,
    Raise,
    Range,
    RepeatArray,
    ResultErr,
    ResultOk,
    Return,
    Stmt,
    StructDecl,
    StructLiteral,
    StructUpdate,
    TraitDecl,
    Try,
    TryBlock,
    TupleExpr,
    Type,
    TypeAlias,
    TypeArray,
    TypeDynTrait,
    TypeFn,
    TypeImplTrait,
    TypeMask,
    TypeName,
    TypeRef,
    TypeSlice,
    TypeTuple,
    TypeUnit,
    TypeVector,
    Unary,
    UnionDecl,
    UnitDecl,
    UseDecl,
    While,
    WhileLet,
    Yield,
    YieldFrom,
    is_i64_type,
    is_isize_type,
    is_usize_type,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse
from runtime.feature_gates import validate_program_features

if TYPE_CHECKING:
    from api.source_map import SourceMap


from backends.python.translator_runtime import (
    _SAFE_BUILTINS,
    _FIXED_POINT,
    _EFFECT_NODES,
    _SKIP_FIELDS,
    _has_effect,
    _fixed_point_specs,
    _sandbox_builtins,
    TypeAssertionError,
    _ConstEvalUnsupported,
    _BINARY_FOLDERS,
    _COMPARE_FOLDERS,
    _eval_const_node,
    _COLLECTION_ANNOTATIONS,
    TypeErrorForBoundary,
    TYPE_MAP,
    _INT_TYPE_BITS,
    _FLOAT_TYPE_NAMES,
    _PRIMITIVE_NUMERIC_TYPES,
    _MODULE_COUNTER,
    MACRO_MAP,
    RUNTIME_FAILURE_CODE,
    RuntimeFailure,
    _debug_argument_positions,
    _strip_debug_specs,
    _runtime_display,
    _runtime_debug,
    _runtime_panic,
    _runtime_catch_unwind,
    _runtime_drop,
    _scope_drop,
    _runtime_mem_forget,
    _runtime_non_exhaustive_match,
    _runtime_assert,
    _runtime_assert_eq,
    _runtime_assert_ne,
    _runtime_at,
    _runtime_at_mut,
    _runtime_rust_len,
    _runtime_rust_slice,
    _runtime_vec_retain,
    _runtime_vec_dedup,
    _runtime_vec_dedup_by,
    _DynValue,
    _runtime_dyn,
    _runtime_dyn_downcast,
    _dyn_missing,
    _runtime_vec_binary_search,
    _runtime_vec_split_at,
    _runtime_vec_is_sorted_by,
    _runtime_vec_starts_with,
    _runtime_vec_ends_with,
    _runtime_vec_windows,
    _runtime_vec_chunks,
    _runtime_vec_chunks_exact,
    _runtime_vec_drop_while,
    _runtime_vec_each_cons,
    _runtime_vec_each_slice,
    _runtime_vec_chunk_while,
    _runtime_vec_group_by,
    _runtime_vec_tally,
    _runtime_vec_interleave,
    _runtime_chain_method,
    _runtime_opt_chain,
    _runtime_struct_with,
    _runtime_vec_rchunks,
    _runtime_vec_rchunks_exact,
    _runtime_vec_concat,
    _runtime_vec_swap_remove,
    _runtime_vec_dedup_by_key,
    _runtime_vec_is_sorted_by_key,
    _runtime_vec_position,
    _runtime_vec_any,
    _runtime_vec_all,
    _runtime_vec_min,
    _runtime_vec_max,
    _runtime_vec_sum,
    _runtime_vec_product,
    _runtime_vec_rev,
    _runtime_vec_skip,
    _runtime_vec_enumerate,
    _runtime_vec_zip,
    _runtime_vec_flatten,
    _runtime_vec_chain,
    _runtime_block_on,
    _runtime_sleep_ms,
    _runtime_spawn,
    _runtime_select,
    _runtime_timeout,
    _runtime_yield_now,
    _runtime_join,
    _runtime_vec_count,
    _runtime_vec_flat_map,
    _runtime_vec_intersperse,
    _runtime_vec_step_by,
    _runtime_vec_split_first,
    _runtime_vec_split_last,
    _runtime_option_and,
    _runtime_option_or,
    _runtime_option_xor,
    _runtime_filter,
    _runtime_take_while,
    _runtime_skip_while,
    _runtime_collect,
    _runtime_member_ref,
    _runtime_vec_push,
    _runtime_vec_pop,
    _runtime_lookup,
    _runtime_vec_get,
    _runtime_vec_truncate,
    _runtime_vec_rotate,
    _runtime_vec_fill,
    _runtime_vec_swap,
    _runtime_vec_extend_from_slice,
    _runtime_vec_resize,
    _runtime_vec_split_off,
    _runtime_vec_partition,
    _runtime_vec_drain,
    _runtime_vec_extract_if,
    _runtime_vec_resize_with,
    _runtime_vec_fill_with,
    _runtime_vec_partition_point,
    _runtime_vec_binary_search_by,
    _runtime_vec_binary_search_by_key,
    _runtime_vec_swap_with_slice,
    _runtime_struct_rest,
    _MapSlot,
    _map_default_value,
    _MapEntry,
    _runtime_map_insert,
    _runtime_map_get,
    _runtime_map_get_mut,
    _runtime_map_remove,
    _runtime_map_retain,
    _runtime_map_keys,
    _runtime_map_values,
    _runtime_map_iter_mut,
    _runtime_map_values_mut,
    _runtime_map_iter,
    _runtime_map_drain,
    _runtime_map_extend,
    _runtime_map_get_key_value,
    _runtime_map_remove_entry,
    _runtime_map_entry,
    _runtime_map_slot_set,
    _runtime_map_slot_aug,
    _runtime_cast,
    _runtime_int_div,
    _runtime_int_rem,
    _runtime_string_repeat,
    _runtime_string_find,
    _runtime_string_rfind,
    _runtime_string_strip,
    _runtime_string_split_once,
    _runtime_string_splitn,
    _runtime_string_rsplit,
    _runtime_string_matches,
    _runtime_string_replacen,
    _runtime_string_split_terminator,
    _runtime_string_rsplit_terminator,
    _runtime_string_lines,
    _runtime_string_is_char_boundary,
    _runtime_string_char_indices,
    _runtime_string_trim_matches,
    _runtime_string_trim_matches_side,
    _runtime_string_to_ascii_lowercase,
    _runtime_string_to_ascii_uppercase,
    _index_window,
    _runtime_string_slice,
    _runtime_string_index_of,
    _runtime_string_last_index_of,
    _runtime_string_includes,
    _runtime_string_char_at,
    _runtime_string_pad,
    _runtime_number_to_base,
    _runtime_number_to_fixed,
    _runtime_number_to_exponential,
    _runtime_number_to_precision,
    _runtime_number_sign,
    _runtime_number_clamp,
    _runtime_number_min,
    _runtime_number_max,
    _runtime_number_checked_add,
    _runtime_number_checked_sub,
    _runtime_number_checked_mul,
    _runtime_number_wrapping_add,
    _runtime_number_wrapping_sub,
    _runtime_number_wrapping_mul,
    _poly_slice,
    _poly_index_of,
    _poly_last_index_of,
    _poly_includes,
    _poly_at,
    _poly_concat,
    _poly_replace_all,
    _poly_char_at,
    _poly_pad,
    _poly_lower,
    _poly_upper,
    _runtime_iter_take,
    _runtime_iter_drop,
    _runtime_iter_to_array,
    _runtime_uri_encode_component,
    _runtime_uri_decode_component,
    _runtime_uri_encode,
    _runtime_uri_decode,
    _runtime_vec_at,
    _runtime_vec_slice,
    _runtime_vec_to_reversed,
    _runtime_vec_to_sorted,
    _runtime_vec_with_index,
    _runtime_vec_join,
    _runtime_vec_includes,
    _runtime_vec_index_of,
    _runtime_vec_last_index_of,
    _runtime_vec_every,
    _runtime_vec_find_last,
    _runtime_vec_find_last_index,
    _runtime_vec_reduce_right,
    _string_char_index,
    _string_range_bounds,
    _runtime_string_replace_range,
    _runtime_string_insert_str,
    _runtime_string_insert,
    _runtime_string_remove,
    _runtime_string_truncate,
    _runtime_string_split_at,
    _runtime_string_split_off,
    _runtime_string_retain,
    _runtime_string_match_indices,
    _runtime_string_split_inclusive,
    _STRING_MUTATORS,
    _STRING_VALUE_MUTATORS,
    _runtime_parse,
    _runtime_char_is_ascii_control,
    _runtime_char_eq_ignore_ascii_case,
    _runtime_char_is_ascii_hexdigit,
    _runtime_char_is_control,
    _runtime_char_len_utf16,
    _runtime_char_len_utf8,
    _runtime_char_is_ascii_punctuation,
    _runtime_char_is_ascii_lowercase,
    _runtime_char_is_ascii_uppercase,
    _runtime_char_is_ascii_whitespace,
    _runtime_char_is_ascii_alphanumeric,
    _runtime_char_is_ascii_digit,
    _runtime_char_is_ascii_alphabetic,
    _runtime_char_to_digit,
    _ResultErrSentinel,
    _OptionNoneSentinel,
    _hashset_new,
    _raise,
    _declares_field,
    _runtime_print_text,
    _builtin_format,
    _builtin_print,
    _fmt,
    _seq_remove,
    _f64_is_nan,
    _f64_is_infinite,
    _f64_is_finite,
    _result_block,
    _StaticBox,
    _MutCell,
    _BinaryHeap,
    _OnceLock,
    _OPTION_MEMBERS,
    _option_member_names,
    _OPTION_PASSTHROUGH_METHODS,
    _OPTION_HELPER_METHODS,
    _CONTAINER_TYPES,
    _METHOD_REWRITES,
    _HOST_TYPES,
    _body_tries,
    _body_yields,
    _Option,
    _ORDERED_FIELD_TYPES,
    _SUPPORTED_DERIVES,
    _COPY_FIELD_TYPES,
    _UNION_FIELD_WIDTHS,
    _VecDeque,
    _LinkedList,
    _frozenset_items,
    _FrozenSet,
    _bitset_items,
    _BitSet,
    _Result,
    _host_lookup,
    _FS_HELPERS,
    _host_chr,
    _TCP_RESPONSE_LIMIT,
    _host_tcp_exchange,
    _host_tls_exchange,
    _TCP_HANDLES,
    _TCP_NEXT_HANDLE,
    _host_tcp_connect,
    _host_tcp_send,
    _host_tcp_recv,
    _host_tcp_close,
    _http_status_text,
    _host_http_send,
    _fs_result,
    _host_fs_read_text,
    _host_fs_write_text,
    _host_fs_read_bytes,
    _host_fs_write_bytes,
    _host_fs_append_text,
    _host_fs_exists,
    _host_fs_remove,
    _host_fs_create_dir,
    _host_fs_metadata_size,
    _host_fs_is_file,
    _host_fs_is_dir,
    _host_time_now_ms,
    _host_time_now_ns,
    _host_time_monotonic_ms,
    _host_time_monotonic_ns,
    _host_time_sleep_ms,
    _SELENIUM_BROWSERS,
    _SELENIUM_NEXT_HANDLE,
    _SELENIUM_EXIT_CLEANUP_REGISTERED,
    _SELENIUM_NETWORK_SCRIPT,
    _selenium_trace,
    _selenium_after_navigation,
    _selenium_escape_field,
    _selenium_close_remaining_browsers,
    _selenium_register_exit_cleanup,
    _selenium_error,
    _selenium_import,
    _selenium_options,
    _selenium_driver,
    _host_selenium_open,
    _host_selenium_goto,
    _selenium_wait_imports,
    _selenium_store_elements,
    _host_selenium_wait_css,
    _host_selenium_query_all_css,
    _selenium_browser_owning,
    _host_selenium_query_all_css_in,
    _selenium_element_or_error,
    _selenium_is_stale,
    _selenium_action_error,
    _selenium_text_of,
    _host_selenium_get_attr,
    _host_selenium_execute_js,
    _host_selenium_get_title,
    _host_selenium_scroll_to,
    _host_selenium_scroll_into_view,
    _host_selenium_clear,
    _host_selenium_wait_ready,
    _selenium_element,
    _selenium_element_error,
    _host_selenium_click,
    _host_selenium_send_keys,
    _host_selenium_text,
    _host_selenium_html,
    _host_selenium_screenshot,
    _host_selenium_quit,
    _host_selenium_is_closed,
    _host_selenium_quit_all,
    _host_selenium_element_screenshot_to_file,
    _host_selenium_execute_cdp,
    _FS_HOST_FUNCTIONS,
    _PythonEnumVariant,
    _PhantomData,
    _runtime_phantom_data,
    _Strong,
    _Cell,
    _runtime_cell_new,
    _runtime_strong_new,
    _runtime_strong_count,
    _runtime_clone,
    _CellGuard,
    _RefCell,
    _UnsafeCell,
    _UNINIT,
    _MaybeUninit,
    _runtime_maybe_uninit_new,
    _ManuallyDrop,
    _runtime_refcell_new,
    _runtime_unsafecell_new,
    _runtime_manual_new,
    _MutRef,
    _runtime_field_ref,
    _runtime_index_ref,
    _runtime_deref_store,
    _ATOMIC_TYPES,
    _Pin,
    _runtime_pin_new,
    _Ordering,
    _Atomic,
    _runtime_atomic_new,
    _MutexGuard,
    _Mutex,
    _Condvar,
    _RwLock,
    _runtime_mutex_new,
    _runtime_rwlock_new,
    _runtime_condvar_new,
    _FREED,
    _RawPtr,
    _runtime_ptr_alloc,
    _runtime_ptr_read,
    _runtime_ptr_write,
    _LANE_ELEMS,
    _lane_round,
    _Lanes,
    _LaneMask,
    _runtime_lanes_splat,
    _runtime_lanes_binop,
    _runtime_lanes_cmp,
    _runtime_mask_select,
    _runtime_mask_any,
    _runtime_mask_all,
    _runtime_mask_count,
    _runtime_ptr_free,
    _Barrier,
    _runtime_barrier_new,
    _JoinHandle,
    _runtime_thread_spawn,
    _Sender,
    _Receiver,
    _runtime_channel_new,
    _runtime_convert,
    _runtime_type_name,
    _runtime_deref,
    _runtime_move,
    _runtime_struct_copy,
    _import_dataclass,
    _import_enum,
    _import_auto,
    _RenameLoads,
    _runtime_namespace,
    _collect_mut_address_names,
    _Json,
    _json_native,
    _json_dumps,
    _json_parse,
    _json_encode,
    _ArrayBuffer,
    _dataview_reader,
    _dataview_writer,
    _DataView,
    _Error,
    __all__,
)


class Translator:
    def __init__(self, *, strict_names: bool = False) -> None:
        #: `check` opts in: an identifier no binder or host name explains is a
        #: diagnostic there. `compile` leaves it off because an inline-language
        #: closure legitimately reads names from the enclosing Python module,
        #: and those names are only visible at exec time, not in this AST.
        self.strict_names = strict_names
        self.namespace: dict = {}
        self.struct_names: set[str] = set()
        self.union_names: set[str] = set()
        # name -> declared parameter type names, for `extern "C"` declarations.
        self.foreign_fns: dict[str, list[str | None]] = {}
        self.union_field_kinds: dict[str, dict[str, tuple[str, int]]] = {}
        self.union_field_type_nodes: dict[str, dict[str, Type]] = {}
        self.struct_fields: dict[str, set[str]] = {}
        self.struct_field_types: dict[str, dict[str, str]] = {}
        self.struct_field_type_nodes: dict[str, dict[str, Type]] = {}
        self._current_impl_type: str | None = None
        #: Names a declaration or binding introduces anywhere in the program,
        #: collected once per program so a bare call can be refused at
        #: translation time instead of failing with a `NameError` at run time.
        self._declared_names: set[str] = set()
        self._call_candidates: set[str] = set()
        #: Names the runtime namespace defines, filled on first use so a
        #: program with no calls pays nothing.
        self._runtime_names: frozenset[str] | None = None
        self.enum_names: set[str] = set()
        self.enum_variants: dict[str, set[str]] = {}
        self.enum_variant_fields: dict[str, dict[str, list[Type]]] = {}
        self.constant_names: set[str] = set()
        # `static mut NAME` becomes a module-level box; reads and writes go
        # through `.value`, so an inner function needs no `global` statement.
        self._static_slots: dict[str, str] = {}
        self.impl_blocks: dict[str, list[ImplBlock]] = {}
        #: `#[extend]` methods, by (type name, method). A host `str` or `int`
        #: cannot grow attributes, so these lower to module-level functions and
        #: the call site is rewritten to reach them (SPEC 14.6).
        self._extend_helpers: dict[tuple[str, str], str] = {}
        #: Trait default methods, by trait name, kept so an `impl` that
        #: omits one can still answer the call (SPEC 10.138).
        self.trait_defaults: dict[str, list[ast.FnDecl]] = {}
        #: Trait methods declared without a body, kept so an impl that omits
        #: one fails at the call with NotImplementedError rather than an
        #: AttributeError naming the struct (SPEC 10.138).
        self.trait_abstract: dict[str, list[ast.FnDecl]] = {}
        #: `const fn` bodies by name, so a call with literal arguments folds.
        self._const_fn_bodies: dict[str, FnDecl] = {}
        self._const_fold_depth = 0
        self._function_signatures: dict[str, list[str | None]] = {}
        self._function_param_types: dict[str, list[Type | None]] = {}
        self._function_param_names: dict[str, list[str]] = {}
        self._function_defaults: dict[str, list[Expr | None]] = {}
        self._function_return_types: dict[str, str | None] = {}
        # The return type *node* of a free function, kept alongside the name
        # above: a `?.` chain needs the `Option<T>` payload, which a flat string
        # no longer carries. Filled in pass 1 like every other type table.
        self._function_return_nodes: dict[str, Type] = {}
        self._method_return_types: dict[tuple[str, str], str | None] = {}
        # The same answers as nodes, so a `?.` chain can read the `Option<T>`
        # payload of `S::make()` or `s.make()` and not only its name.
        self._method_return_nodes: dict[tuple[str, str], Type] = {}
        self.generic_struct_names: set[str] = set()
        self.generic_type_names: set[str] = set()
        self.type_aliases: dict[str, Type] = {}
        self.type_alias_params: dict[str, list[str]] = {}
        self._vec_dyn_bindings: dict[str, str] = {}
        self._lane_hint: tuple[str, int, str | None] | None = None
        self._loop_contexts: list[tuple[str | None, str | None, str | None]] = []
        # Labelled block exits carry a value: id -> (result slot, break flag).
        self._block_label_values: dict[str, tuple[str, str]] = {}
        # How many `async fn` bodies enclose the expression being translated.
        # `await` is only legal at a depth above zero, and the Python lane needs
        # the depth to decide between `await` and a refusal.
        self._async_fn_depth = 0
        # One entry per open block scope: the droppable bindings that scope
        # owns, as (name, declaration line). CPython's refcount runs `__del__`
        # at frame exit, which is far too late for `break` out of a loop body
        # or for a nested block; these lists let the translator emit the drop
        # where Rust would.
        self._drop_scopes: list[list[tuple[str, int]]] = []
        # One entry per open block scope that carries `errdefer`: those markers,
        # so an explicit `return Err(..)` inside the scope can run them before
        # it leaves. A `?` leaves through `_ResultErrSentinel` instead, which
        # the block's own handler covers; the two paths never both run.
        self._err_defer_frames: list[list[ErrDeferStmt]] = []
        self._loop_scope_depths: list[int] = []
        # One entry per open block scope: the source names that scope binds.
        # Python has a single namespace per function, so a `let` that shadows an
        # outer binding would overwrite it; the block saves the outer value and
        # puts it back at exit so the rest of the function still sees it.
        self._visible_names: list[set[str]] = [set()]
        self._shadow_counter = 0
        self._temp_counter = 0
        self._binding_types: dict[str, str] = {}
        #: Declared or suffix unit per binding, used by a runtime `as` cast to
        #: fold the scale factor (`250_cm as f64<m>` is 2.5).
        self._binding_units: dict[str, str] = {}
        self._copy_struct_types: set[str] = set()
        self._hash_struct_types: set[str] = set()
        self._ord_struct_types: set[str] = set()
        # Every trait a struct promises, derive or written impl, collected in
        # pass 1 so an expression translated before the struct can still ask.
        self._declared_traits: dict[str, set[str]] = {}
        self._manual_traits: dict[str, set[str]] = {}
        self._exception_names: set[str] = set()
        self._drop_struct_types: set[str] = set()
        self._map_value_types: dict[str, str] = {}
        # The payload name of an `Option<T>` binding, so a `?.` chain knows the
        # struct its field steps run on. `_binding_types` records only "Option".
        self._option_value_types: dict[str, str] = {}
        self._immutable_bindings: set[str] = set()
        #: Bindings whose annotation is a reference (`&T` / `&mut T`); only
        #: those may be the target under a `*` assignment (Tier 2.6).
        self._reference_bindings: set[str] = set()
        #: Bindings represented by a `_MutCell` because their address is taken
        #: with `&mut name` (Tier 3: scalar references cross a call boundary).
        self._cell_bindings: set[str] = set()
        self._address_taken: set[str] = set()
        # R1-5: bindings whose value is a string the front end can name. An
        # annotation goes through `_binding_types`; `let s = "hi"` does not,
        # so the method check needs this extra map to refuse `s.lenth()`.
        self._string_bindings: set[str] = set()
        self._slot_bindings: set[str] = set()
        self._numeric_types: dict[str, str] = {}
        self._return_numeric_type: str | None = None
        self._return_type_name: str | None = None
        self.target_width: int = HOST_TARGET_WIDTH
        self._method_handlers = {
            method: tuple(
                getattr(Translator, handler_name) for handler_name in handler_names
            )
            for method, handler_names in self._METHOD_HANDLER_NAMES.items()
        }

    # ---- entry -------------------------------------------------------------

    def translate_program(
        self, program: Program, *, extra_names: Iterable[str] = ()
    ) -> ast.Module:
        # `extra_names` is the REPL's: a session compiles one line at a time,
        # so `twice` was declared in a file that is already in the namespace
        # and no longer in this program. The caller that owns that namespace
        # says which names it holds.
        # Ownership is a language rule, not a backend rule: check it once here
        # so every translation path (run, check, compile) reports the same E009.
        from backends.move_check import check_moves

        check_moves(program)
        # R1-4: units are checked once here so every translation entry point
        # (run, check, compile) reports the same E017.
        from compiler.units import build_unit_table, check_units

        check_units(program)
        self._unit_table = build_unit_table(program)
        validate_program_features(program)
        # `monomorphize` builds a fresh `Program`, so the names the configuration
        # dropped are read before that copy is made.
        dropped = frozenset(getattr(program, "cfg_dropped", ()))
        program = monomorphize(program)
        # R1-5: collect the names a binder introduces in one walk of the
        # program, before any body is translated. A bare call to a name that
        # is not in this set is an E003 here, which is the same place `check`
        # and `run` both pass through.
        from compiler.analysis.names import (
            bound_names,
            callable_candidates,
            type_names,
        )

        self._declared_names = bound_names(program) | set(dropped) | set(extra_names)
        self._call_candidates = callable_candidates(program) | set(extra_names)
        self._declared_types = type_names(program)
        # The sets above are program-wide, so a name bound in one function
        # answers a use in another and the mistake survives to run time as a
        # bare `NameError`. `compiler/analysis/scope.py` answers the question
        # the sets cannot: which `Ident` nodes no enclosing scope answers. The
        # identity set is built once; a node the walk never visits (because a
        # later pass rewrote the tree) simply keeps the coarse answer, so this
        # can only add refusals, never remove one.
        self._unresolved_idents: set[int] = set()
        from compiler.analysis.scope import unresolved as scope_unresolved

        allow = (
            self._host_names()
            | set(self._METHOD_HANDLER_NAMES)
            | set(_METHOD_REWRITES)
            | set(extra_names)
            | set(dropped)
        )
        self._unresolved_idents = {
            id(finding.node)
            for finding in scope_unresolved(program, allow)
            if getattr(finding, "node", None) is not None
        }
        if self.strict_names:
            self._check_known_types(program)
        self.struct_names.clear()
        self.struct_fields.clear()
        self.struct_field_types.clear()
        self.struct_field_type_nodes.clear()
        self._current_impl_type = None
        self.enum_names.clear()
        self.enum_variants.clear()
        self.enum_variant_fields.clear()
        self.constant_names.clear()
        self._static_slots.clear()
        self.generic_struct_names.clear()
        self.generic_type_names.clear()
        self.type_aliases.clear()
        self.type_alias_params.clear()
        self._vec_dyn_bindings.clear()
        self._loop_contexts.clear()
        self._block_label_values.clear()
        self._async_fn_depth = 0
        self._drop_scopes = []
        self._loop_scope_depths = []
        self._visible_names = [set()]
        self._shadow_pending_slots = []
        self._shadow_counter = 0
        self._temp_counter = 0
        self._binding_types.clear()
        self._binding_units.clear()
        self._copy_struct_types.clear()
        self._hash_struct_types.clear()
        self._ord_struct_types.clear()
        self._declared_traits.clear()
        self._manual_traits.clear()
        self._exception_names.clear()
        self._drop_struct_types.clear()
        self._map_value_types.clear()
        self._option_value_types.clear()
        self._immutable_bindings.clear()
        self._slot_bindings.clear()
        self._numeric_types.clear()
        self._return_numeric_type = None
        self._return_type_name = None
        self._return_type = None
        self._const_fn_bodies.clear()
        self._function_signatures.clear()
        self._function_param_types.clear()
        self._function_return_types.clear()
        self._function_return_nodes.clear()
        self._method_return_types.clear()
        self._method_return_nodes.clear()
        self.impl_blocks.clear()
        self._extend_helpers.clear()
        # Pass 1: collect struct / enum / impl names.
        from compiler.analysis.termination import check_program

        self._proven_terminating = check_program(program)
        for item in program.items:
            if isinstance(item, TypeAlias):
                self.type_aliases[item.name] = item.ty
                self.type_alias_params[item.name] = [
                    param.name for param in item.generics
                ]
        for item in program.items:
            if isinstance(item, StructDecl):
                self.struct_names.add(item.name)
                self.struct_fields[item.name] = {
                    name for name, _ty, _is_pub in item.fields
                }
                self.struct_field_types[item.name] = {
                    name: ty.name
                    for name, ty, _is_pub in item.fields
                    if isinstance(ty, TypeName)
                }
                self.struct_field_type_nodes[item.name] = {
                    name: ty for name, ty, _is_pub in item.fields
                }
                for attr in item.attributes:
                    if attr.name != "derive":
                        continue
                    for part in attr.args.split(","):
                        trait = part.strip()
                        if trait:
                            self._declared_traits.setdefault(item.name, set()).add(
                                trait
                            )
                if item.generics:
                    self.generic_struct_names.add(item.name)
                    self.generic_type_names.update(
                        param.name for param in item.generics
                    )
            elif isinstance(item, ExceptionDecl):
                # An exception is a struct that python may raise, so it joins
                # the same registries: field types, literals and `e.field` all
                # work without a second set of rules.
                self._exception_names.add(item.name)
                self.struct_names.add(item.name)
                self.struct_fields[item.name] = {
                    name for name, _ty, _is_pub in item.fields
                }
                self.struct_field_types[item.name] = {
                    name: ty.name
                    for name, ty, _is_pub in item.fields
                    if isinstance(ty, TypeName)
                }
                self.struct_field_type_nodes[item.name] = {
                    name: ty for name, ty, _is_pub in item.fields
                }
            elif isinstance(item, UnionDecl):
                self.union_names.add(item.name)
                kinds: dict[str, tuple[str, int]] = {}
                nodes: dict[str, Type] = {}
                for name, ty, _is_pub in item.fields:
                    kind = getattr(ty, "name", None)
                    if kind not in _UNION_FIELD_WIDTHS:
                        raise TranslateError(
                            f"union {item.name}: field `{name}` is "
                            f"{kind or 'not a scalar'}; a union field must be an "
                            "integer, float or bool so every backend can share "
                            "the same bytes",
                            item.line,
                            item.col,
                        )
                    width = _UNION_FIELD_WIDTHS[kind]
                    if kind in {"usize", "isize"}:
                        width = self.target_width // 8
                    kinds[name] = (kind, width)
                    nodes[name] = ty
                self.union_field_kinds[item.name] = kinds
                self.union_field_type_nodes[item.name] = nodes
            elif isinstance(item, EnumDecl):
                self.enum_names.add(item.name)
                self.enum_variants[item.name] = {
                    variant.name for variant in item.variants
                }
                self.enum_variant_fields[item.name] = {
                    variant.name: list(variant.fields)
                    for variant in item.variants
                    if variant.fields
                }
            elif isinstance(item, ConstDecl):
                self.constant_names.add(item.name)
            elif isinstance(item, FnDecl):
                if item.body is None and item.abi is not None:
                    self.foreign_fns[item.name] = [
                        self._binding_type_name(param.ty) for param in item.params
                    ]
                self._function_param_types[item.name] = [
                    param.ty for param in item.params
                ]
                self._function_param_names[item.name] = [
                    param.pattern.name
                    if isinstance(param.pattern, PatIdent)
                    else f"arg{index}"
                    for index, param in enumerate(item.params)
                ]
                self._function_defaults[item.name] = [
                    param.default for param in item.params
                ]
                self._function_signatures[item.name] = [
                    None
                    if self._dyn_trait_name(param.ty)
                    else self._binding_type_name(param.ty)
                    for param in item.params
                ]
                self._function_return_types[item.name] = self._binding_type_name(
                    item.ret
                )
                if item.ret is not None:
                    self._function_return_nodes[item.name] = item.ret
                if item.is_const and item.body is not None:
                    self._const_fn_bodies[item.name] = item
            elif isinstance(item, TraitDecl):
                # Recorded in the pre-scan because struct classes are emitted
                # before the trait item itself is translated (SPEC 10.138).
                self.trait_defaults.setdefault(item.name, [])
                self.trait_abstract.setdefault(item.name, [])
                for trait_item in item.items:
                    if trait_item.fn is None:
                        continue
                    if trait_item.fn.body is not None:
                        self.trait_defaults[item.name].append(trait_item.fn)
                    else:
                        self.trait_abstract[item.name].append(trait_item.fn)
            elif isinstance(item, ImplBlock):
                target = self._type_name_of(item.ty)
                if self._is_extend_impl(item):
                    for method in item.items:
                        if isinstance(method, FnDecl):
                            if (target, method.name) in self._extend_helpers:
                                from backends.errors import UpdateExtensionError

                                raise UpdateExtensionError(
                                    f"two `#[extend]` blocks declare `{method.name}`"
                                    f" on {target}",
                                    getattr(method, "line", 0),
                                    getattr(method, "col", 0),
                                    getattr(method, "span", None),
                                )
                            self._extend_helpers[target, method.name] = (
                                self._extend_helper_name(target, method.name)
                            )
                            self._method_return_types[target, method.name] = (
                                self._binding_type_name(method.ret)
                            )
                            if method.ret is not None:
                                self._method_return_nodes[target, method.name] = (
                                    method.ret
                                )
                    continue
                self.impl_blocks.setdefault(target, []).append(item)
                if isinstance(item.trait, TypeName):
                    # A hand-written `impl Ord`/`impl Hash` does not lower to
                    # `<` or to `__hash__` on this lane, so it must not count
                    # as the promise; it is recorded only to explain why.
                    self._manual_traits.setdefault(target, set()).add(item.trait.name)
                for method in item.items:
                    if isinstance(method, FnDecl):
                        self._method_return_types[(target, method.name)] = (
                            self._binding_type_name(method.ret)
                        )
                        if method.ret is not None:
                            self._method_return_nodes[target, method.name] = method.ret

        # Copy-ness of a struct may depend on another `#[derive(Copy)]` struct
        # declared later in the file, so resolve it to a fixed point before
        # `translate_struct` validates any single struct on its own.
        self._resolve_derived_copy_structs(program)

        # Pass 2: emit statements. impl blocks are consumed here.
        body: list[ast.stmt] = []
        emitted_classes: set[str] = set()
        struct_items = [item for item in program.items if isinstance(item, StructDecl)]
        for item in order_struct_declarations(struct_items):
            body.append(self.translate_struct(item))
            emitted_classes.add(item.name)
        for item in program.items:
            if isinstance(item, ExceptionDecl):
                body.append(self.translate_exception(item))
                emitted_classes.add(item.name)
        for item in program.items:
            if isinstance(item, UnionDecl):
                body.append(self.translate_union(item))
                emitted_classes.add(item.name)

        self._proven_terminating = check_program(program)
        for item in program.items:
            if isinstance(item, UnitDecl):
                # R1-4: units are erased, so a declaration emits no Python.
                continue
            if isinstance(item, ImplBlock):
                continue
            if isinstance(item, StructDecl):
                continue
            if isinstance(item, ExceptionDecl):
                continue
            if isinstance(item, UnionDecl):
                continue
            elif isinstance(item, EnumDecl):
                body.append(self.translate_enum(item))
                emitted_classes.add(item.name)
            else:
                body.extend(self.translate_item(item))

        # `#[extend]` methods become module-level functions: the host type owns
        # no such attribute, so there is nothing to attach them to.
        for item in program.items:
            if isinstance(item, ImplBlock) and self._is_extend_impl(item):
                target = self._type_name_of(item.ty)
                previous_impl_type = self._current_impl_type
                self._current_impl_type = target
                try:
                    for method in item.items:
                        if not isinstance(method, FnDecl):
                            continue
                        fn_ast = self.translate_fn(method, is_method=True)
                        fn_ast.name = self._extend_helpers[target, method.name]
                        body.append(fn_ast)
                finally:
                    self._current_impl_type = previous_impl_type

        # Orphan impl blocks.
        for target, impls in self.impl_blocks.items():
            if target in emitted_classes:
                continue
            methods: list[ast.stmt] = []
            for impl in impls:
                methods.extend(self._impl_methods(impl))
            if not methods:
                methods = [ast.Pass()]
            body.append(
                ast.ClassDef(
                    name=target,
                    bases=[],
                    keywords=[],
                    body=methods,
                    decorator_list=[],
                )
            )

        for node in body:
            if not isinstance(node, ast.ClassDef):
                continue
            names = {
                item.name for item in node.body if isinstance(item, ast.FunctionDef)
            }
            if "drop" not in names:
                continue
            if node.name in self._copy_struct_types:
                raise TranslateError(
                    "a type with a drop method cannot derive Copy",
                    getattr(node, "lineno", 0),
                    getattr(node, "col_offset", 0),
                )
            # The user method is the language's destructor; CPython's refcount
            # calls it at scope exit, matching Rust's Drop.
            node.body.append(
                ast.parse(
                    "def __del__(self):\n"
                    "    if not getattr(self, '_polyglot_dropped', False):\n"
                    "        self._polyglot_dropped = True\n"
                    "        self.drop()\n"
                ).body[0]
            )
        return ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))

    def compile_rust(
        self,
        program: Program,
        *,
        sandbox: bool = False,
        target_width: int | None = None,
    ) -> dict:
        import types

        if target_width is not None and target_width not in (32, 64):
            raise ValueError(f"target width must be 32 or 64, got {target_width}")
        self.target_width = HOST_TARGET_WIDTH if target_width is None else target_width
        module = self.translate_program(program)
        self.source_map = _apply_source_lines(module, program)
        code = compile(module, "<polyglot>", "exec")
        module_name = f"_polyglot_generated_{next(_MODULE_COUNTER)}"
        ns = _runtime_namespace(target_width)

        # Register the namespace as a module so @dataclass can look it up
        # via sys.modules[cls.__module__]. A unique name avoids clobbering
        # previously compiled programs.
        mod = types.ModuleType(module_name)
        mod.__dict__.update(ns)
        mod.__dict__["__name__"] = module_name
        sys.modules[module_name] = mod
        if sandbox:
            mod.__dict__["__builtins__"] = _sandbox_builtins()
        exec(code, mod.__dict__)  # noqa: S102
        self.namespace = mod.__dict__
        return mod.__dict__

    # ---- items -------------------------------------------------------------

    def _foreign_stub(self, item: FnDecl) -> ast.stmt:
        """Emit a stub that refuses at run time (SPEC 8.23.15).

        python has no linker, so the declaration cannot be honoured. Refusing
        when the function is *called* keeps `polyglot check` honest: the
        program is well formed, it just cannot run on this backend.
        """
        params = ast.arguments(
            posonlyargs=[],
            args=[
                ast.arg(arg=param.pattern.name)
                for param in item.params
                if isinstance(param.pattern, PatIdent)
            ],
            vararg=None,
            kwonlyargs=[],
            kw_defaults=[],
            kwarg=None,
            defaults=[],
        )
        message = (
            f"polyglot: '{item.name}' is a foreign declaration; the python "
            "backend has no linker. Run this program on the c99, zig or rust "
            "backend."
        )
        func = ast.FunctionDef(
            name=item.name,
            args=params,
            body=[
                ast.Raise(
                    exc=ast.Call(
                        func=ast.Name(id="RuntimeError", ctx=ast.Load()),
                        args=[ast.Constant(value=message)],
                        keywords=[],
                    ),
                    cause=None,
                )
            ],
            decorator_list=[],
            returns=None,
        )
        return func

    # The registries the expression pass consults to decide whether a name is a
    # type, a variant or a struct literal. A block-scoped declaration joins them
    # for the length of its block and is taken back out at the block's exit.
    _BLOCK_ITEM_REGISTRIES = (
        "struct_names",
        "struct_fields",
        "struct_field_types",
        "struct_field_type_nodes",
        "enum_names",
        "enum_variants",
        "enum_variant_fields",
        "_exception_names",
    )

    def _snapshot_block_items(self) -> list[tuple[set[str] | dict, set[str] | dict]]:
        """Save the type registries so a nested declaration cannot leak out."""
        return [
            (registry, registry.copy())
            for registry in (
                getattr(self, attr) for attr in self._BLOCK_ITEM_REGISTRIES
            )
        ]

    def _restore_block_items(
        self, snapshot: list[tuple[set[str] | dict, set[str] | dict]]
    ) -> None:
        for live, saved in snapshot:
            live.clear()
            live.update(saved)

    def _register_block_item(self, item: Item) -> None:
        """Teach the expression pass a type declared inside a block.

        `translate_item` emits the class where the declaration stands, but every
        registry the expression pass consults is filled from the program's top
        level only. A block-scoped type therefore stays invisible: `E::A(-18)`
        decays to a bare `A(...)` and `S { x: 1 }` decays to a dict, so the
        class is emitted and nothing can reach it -- `NameError` in this lane
        where the other lanes answer a value.
        """
        if isinstance(item, (StructDecl, ExceptionDecl)):
            self.struct_names.add(item.name)
            self.struct_fields[item.name] = {name for name, _ty, _is_pub in item.fields}
            self.struct_field_types[item.name] = {
                name: ty.name
                for name, ty, _is_pub in item.fields
                if isinstance(ty, TypeName)
            }
            self.struct_field_type_nodes[item.name] = {
                name: ty for name, ty, _is_pub in item.fields
            }
            if isinstance(item, ExceptionDecl):
                self._exception_names.add(item.name)
        elif isinstance(item, EnumDecl):
            self.enum_names.add(item.name)
            self.enum_variants[item.name] = {variant.name for variant in item.variants}
            self.enum_variant_fields[item.name] = {
                variant.name: list(variant.fields)
                for variant in item.variants
                if variant.fields
            }

    def translate_item(self, item: Item) -> list[ast.stmt]:
        if isinstance(item, FnDecl):
            if item.body is None and item.abi is not None:
                return [self._foreign_stub(item)]
            return [self.translate_fn(item)]
        if isinstance(item, StructDecl):
            return [self.translate_struct(item)]
        if isinstance(item, EnumDecl):
            return [self.translate_enum(item)]
        if isinstance(item, ImplBlock):
            target = self._type_name_of(item.ty)
            methods: list[ast.stmt] = self._impl_methods(item)
            if not methods:
                methods = [ast.Pass()]
            cls = ast.ClassDef(
                name=target,
                bases=[],
                keywords=[],
                body=methods,
                decorator_list=[],
            )
            out: list[ast.stmt] = [cls]
            return out
        if isinstance(item, ConstDecl):
            return [self.translate_const(item)]
        if isinstance(item, UseDecl):
            return []
        if isinstance(item, ImportDecl):
            return []
        if isinstance(item, ModDecl):
            out2: list[ast.stmt] = []
            for sub in item.items or []:
                out2.extend(self.translate_item(sub))
            return out2
        if isinstance(item, TypeAlias):
            return []
        if isinstance(item, TraitDecl):
            return [self.translate_trait(item)]
        raise TranslateError(
            f"unsupported item {type(item).__name__}",
            getattr(item, "line", 0),
            getattr(item, "col", 0),
        )

    # ---- fn ----------------------------------------------------------------

    def translate_fn(
        self,
        fn: FnDecl,
        *,
        is_method: bool = False,
    ) -> ast.FunctionDef | ast.AsyncFunctionDef:
        from compiler.analysis.termination import check_function

        check_function(
            fn, proven_terminating=getattr(self, "_proven_terminating", None)
        )
        # Address-taken names are function-local: a `let mut x` in another
        # function must not turn this function's `x` into a cell.
        self._cell_bindings = set()
        self._address_taken = set()
        _collect_mut_address_names(fn, self._address_taken)
        params: list[ast.arg] = [self.translate_fn_param(p) for p in fn.params]
        has_self = bool(params) and params[0].arg == "self"
        if is_method and not has_self:
            params.insert(0, ast.arg(arg="self", annotation=None))
        args = ast.arguments(
            posonlyargs=[],
            args=params,
            vararg=None,
            kwonlyargs=[],
            kw_defaults=[],
            kwarg=None,
            defaults=[
                self.translate_expr(param.default)
                for param in fn.params
                if param.default is not None
            ],
        )
        previous_binding_types = self._binding_types
        previous_binding_units = self._binding_units
        self._binding_types = {
            param.pattern.name: name
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            for name in [self._binding_type_name(param.ty)]
            if name is not None
        }
        self._binding_units = {
            param.pattern.name: param.ty.unit
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            and isinstance(param.ty, TypeName)
            and param.ty.unit is not None
        }
        if is_method and self._current_impl_type is not None:
            # `self.iter()` must lower to the collection rewrite inside an
            # `impl Vec` body, `#[extend]` or not: the receiver carries no
            # annotation, so the impl target is its type.
            self._binding_types.setdefault("self", self._current_impl_type)
        body: list[ast.stmt] = []
        previous_map_value_types = self._map_value_types
        self._map_value_types = {
            param.pattern.name: value_type
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            for value_type in [self._map_value_type_name(param.ty)]
            if value_type is not None
        }
        # `p: Option<S>` is a chain subject: the payload name lets `p?.x`
        # check the field against `S` instead of the `Option` wrapper.
        previous_option_value_types = self._option_value_types
        self._option_value_types = {
            param.pattern.name: payload
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            for payload in [self._option_value_type_name(param.ty)]
            if payload is not None
        }
        previous_immutable_bindings = self._immutable_bindings
        self._immutable_bindings = {
            param.pattern.name
            for param in fn.params
            if isinstance(param.pattern, PatIdent) and not param.pattern.mutable
        }
        previous_slot_bindings = self._slot_bindings
        self._slot_bindings = set(previous_slot_bindings)
        previous_numeric_types = self._numeric_types
        self._numeric_types = {
            param.pattern.name: numeric
            for param in fn.params
            if isinstance(param.pattern, PatIdent)
            for numeric in [self._numeric_type_name(param.ty)]
            if numeric is not None
        }
        previous_vec_dyn = self._vec_dyn_bindings
        self._vec_dyn_bindings = dict(previous_vec_dyn)
        for param in fn.params:
            if isinstance(param.pattern, PatIdent):
                elem = self._vec_dyn_elem(param.ty)
                if elem is not None:
                    self._vec_dyn_bindings[param.pattern.name] = elem
        previous_self_mutable = getattr(self, "_self_receiver_mutable", True)
        self._self_receiver_mutable = True
        if fn.params and isinstance(fn.params[0].pattern, PatRef):
            receiver = fn.params[0].pattern
            if isinstance(receiver.inner, PatIdent) and receiver.inner.name == "self":
                self._self_receiver_mutable = receiver.mutable
        previous_return_numeric = self._return_numeric_type
        self._return_numeric_type = self._numeric_type_name(fn.ret)
        previous_return_type_name = self._return_type_name
        previous_async_depth = self._async_fn_depth
        self._async_fn_depth = previous_async_depth + (1 if fn.is_async else 0)
        previous_visible_names = self._visible_names
        self._visible_names = [
            {
                param.pattern.name
                for param in fn.params
                if isinstance(param.pattern, PatIdent)
            }
            | {"self"}
        ]
        previous_return_type = getattr(self, "_return_type", None)
        previous_block_items = self._snapshot_block_items()
        self._return_type = fn.ret
        self._return_type_name = (
            None if self._dyn_trait_name(fn.ret) else self._binding_type_name(fn.ret)
        )
        try:
            copy_params = [
                name
                for name, ty in self._binding_types.items()
                if ty in self._copy_struct_types and name != "self"
            ]
            if fn.body is not None:
                body = self.translate_block_as_fn_body(fn.body)
                body[0:0] = [
                    ast.Assign(
                        targets=[ast.Name(id=name, ctx=ast.Store())],
                        value=ast.Call(
                            func=ast.Name(id="_polyglot_copy", ctx=ast.Load()),
                            args=[ast.Name(id=name, ctx=ast.Load())],
                            keywords=[],
                        ),
                    )
                    for name in copy_params
                ]
        finally:
            self._binding_types = previous_binding_types
            self._binding_units = previous_binding_units
            self._self_receiver_mutable = previous_self_mutable
            self._map_value_types = previous_map_value_types
            self._option_value_types = previous_option_value_types
            self._immutable_bindings = previous_immutable_bindings
            self._slot_bindings = previous_slot_bindings
            self._numeric_types = previous_numeric_types
            self._return_numeric_type = previous_return_numeric
            self._return_type_name = previous_return_type_name
            self._return_type = previous_return_type
            self._async_fn_depth = previous_async_depth
            self._vec_dyn_bindings = previous_vec_dyn
            self._visible_names = previous_visible_names
            self._restore_block_items(previous_block_items)
        if not body:
            body = [ast.Pass()]
        if (
            isinstance(fn.ret, TypeName)
            and fn.ret.name in {"Iterator", "Generator"}
            and not _body_yields(fn.body)
        ):
            # Declared `Iterator<T>` with no `yield` anywhere: still a generator,
            # and it must complete at the first advance. CPython decides
            # generator-ness by compiling the body, so `yield from empty()` would
            # otherwise delegate to `None` and raise TypeError. An unreachable
            # `yield` is the only way to say that in Python.
            body.append(
                ast.If(
                    test=ast.Constant(value=False),
                    body=[ast.Expr(value=ast.Yield(value=None))],
                    orelse=[],
                )
            )
        if (
            isinstance(fn.ret, TypeName)
            and fn.ret.name == "Result"
            and len(fn.ret.args) == 2
        ):
            body = [
                ast.Try(
                    body=body,
                    handlers=[
                        ast.ExceptHandler(
                            type=ast.Name(
                                id="_ResultErrSentinel",
                                ctx=ast.Load(),
                            ),
                            name="_polyglot_result_error",
                            body=[
                                ast.Return(
                                    value=ast.Attribute(
                                        value=ast.Name(
                                            id="_polyglot_result_error",
                                            ctx=ast.Load(),
                                        ),
                                        attr="result",
                                        ctx=ast.Load(),
                                    )
                                )
                            ],
                        )
                    ],
                    orelse=[],
                    finalbody=[],
                )
            ]
        if (
            isinstance(fn.ret, TypeName)
            and fn.ret.name == "Option"
            and _body_tries(fn.body)
        ):
            # `?` on an `Option` unwinds to here. Wrapping only the functions
            # that actually try keeps the other `Option` functions unchanged.
            body = [
                ast.Try(
                    body=body,
                    handlers=[
                        ast.ExceptHandler(
                            type=ast.Name(
                                id="_OptionNoneSentinel",
                                ctx=ast.Load(),
                            ),
                            name="_polyglot_option_none",
                            body=[
                                ast.Return(
                                    value=ast.Call(
                                        func=ast.Attribute(
                                            value=ast.Name(
                                                id="_Option", ctx=ast.Load()
                                            ),
                                            attr="none",
                                            ctx=ast.Load(),
                                        ),
                                        args=[],
                                        keywords=[],
                                    )
                                )
                            ],
                        )
                    ],
                    orelse=[],
                    finalbody=[],
                )
            ]
        ret: ast.expr | None = (
            self.translate_type(fn.ret) if fn.ret is not None else None
        )
        decorators: list[ast.expr] = []
        # impl method without self -> associated function, expose as
        # @staticmethod so `Point.new(x, y)` binds correctly.
        if is_method and not has_self:
            decorators.append(ast.Name(id="staticmethod", ctx=ast.Load()))
        if fn.is_async:
            return ast.AsyncFunctionDef(
                name=fn.name,
                args=args,
                body=body,
                decorator_list=decorators,
                returns=ret,
                type_comment=None,
            )
        return ast.FunctionDef(
            name=fn.name,
            args=args,
            body=body,
            decorator_list=decorators,
            returns=ret,
            type_comment=None,
        )

    def translate_fn_param(self, p: FnParam) -> ast.arg:
        pat = p.pattern
        if isinstance(pat, PatRef):
            pat = pat.inner
        if isinstance(pat, PatIdent):
            name = pat.name
        elif isinstance(pat, PatWildcard):
            name = "_"
        else:
            raise TranslateError(
                f"unsupported fn parameter pattern {type(pat).__name__}",
                p.line,
                p.col,
            )
        if name == "self":
            return ast.arg(arg="self", annotation=None)
        if isinstance(p.ty, TypeRef):
            self._reference_bindings.add(name)
            pointee = self._binding_type_name(p.ty.inner)
            if pointee in _PRIMITIVE_NUMERIC_TYPES or pointee == "bool":
                self._cell_bindings.add(name)
        return ast.arg(arg=name, annotation=self._type_or_object(p.ty))

    def translate_block_as_fn_body(self, block: Block) -> list[ast.stmt]:
        if block.label_id is not None:
            setup, result_name = self._emit_labeled_block(block)
            setup.append(
                ast.Return(
                    value=self._coerce_return_value(
                        ast.Name(id=result_name, ctx=ast.Load())
                    )
                )
            )
            return setup
        if (
            block.tail is not None
            and isinstance(block.tail, Block)
            and block.tail.label_id is not None
        ):
            setup, result_name = self._emit_labeled_block(block.tail)
            setup.append(
                ast.Return(
                    value=self._coerce_return_value(
                        ast.Name(id=result_name, ctx=ast.Load())
                    )
                )
            )
            return setup
        body: list[ast.stmt] = []
        statements = list(block.stmts)
        last_value: Expr | None = None
        # A final `if`/`match` with statements inside its branches is parsed
        # as a statement rather than as `Block.tail`; when the function
        # returns a value it is that expression, so lower it as the result.
        if (
            block.tail is None
            and statements
            and isinstance(statements[-1], ExprStmt)
            and isinstance(statements[-1].expr, (IfExpr, MatchExpr))
            and self._return_type is not None
            and not isinstance(self._return_type, TypeUnit)
        ):
            last_value = statements.pop().expr
        head, deferred, err_deferred = self._split_defer_stmts(statements)
        err_frame = False
        if err_deferred:
            self._err_defer_frames.append(err_deferred)
            err_frame = True
        try:
            for stmt in head:
                body.extend(self.translate_stmt(stmt))
            inner: list[ast.stmt] = []
            for stmt in statements[len(head) :]:
                if isinstance(stmt, (DeferStmt, ErrDeferStmt)):
                    continue
                inner.extend(self.translate_stmt(stmt))
            if last_value is not None:
                inner.extend(self._value_result_stmts(last_value, None))
            if block.tail is not None:
                self._check_type_boundary(
                    self._known_expr_type(block.tail),
                    self._return_type_name,
                    block.tail.line,
                    block.tail.col,
                    getattr(block.tail, "span", None),
                )
                if self._block_valued(block.tail):
                    # A tail `match` whose arms run statements cannot become a
                    # lambda expression: `return` inside an arm must leave the
                    # function, not the lambda. Lower it as statements that yield
                    # the function result.
                    inner.extend(self._value_result_stmts(block.tail, None))
                else:
                    inner.extend(self._err_return_statements(block.tail))
                    inner.append(
                        ast.Return(
                            value=self._coerce_return_value(
                                self.translate_expr(block.tail),
                            ),
                        )
                    )
            if deferred or err_deferred:
                body.append(self._defer_exit(inner, deferred, err_deferred))
            else:
                body.extend(inner)
        finally:
            if err_frame:
                self._err_defer_frames.pop()
        return body

    # ---- struct ------------------------------------------------------------

    def _resolve_derived_copy_structs(self, program: Program) -> None:
        declared = {
            item.name: item
            for item in program.items
            if isinstance(item, StructDecl)
            and any(
                attr.name == "derive"
                and "Copy" in {part.strip() for part in attr.args.split(",")}
                for attr in item.attributes
            )
        }
        changed = True
        while changed:
            changed = False
            for name, item in declared.items():
                if name in self._copy_struct_types:
                    continue
                copyable = True
                for _fname, ty, _is_pub in item.fields:
                    base = getattr(ty, "name", None)
                    if base == "PhantomData":
                        continue
                    if base in _COPY_FIELD_TYPES or base in self._copy_struct_types:
                        continue
                    copyable = False
                    break
                if copyable:
                    self._copy_struct_types.add(name)
                    changed = True

    def translate_union(self, decl: UnionDecl) -> ast.ClassDef:
        """Emit a buffer-backed class whose properties share one byte range."""
        kinds = self.union_field_kinds[decl.name]
        size = max(width for _kind, width in kinds.values())
        lines = [
            f"class {decl.name}(_UnionBase):",
            "    __slots__ = ()",
            "    _KINDS = {"
            + ", ".join(f"{name!r}: {kind!r}" for name, (kind, _w) in kinds.items())
            + "}",
            f"    _SIZE = {size}",
        ]
        for name in kinds:
            lines.append(
                f"    {name} = property("
                f'lambda self: self._read("{name}"), '
                f'lambda self, value: self._write("{name}", value))'
            )
        module = ast.parse("\n".join(lines) + "\n")
        return module.body[0]

    def translate_exception(self, e: ExceptionDecl) -> ast.ClassDef:
        """Emit the exception class as a dataclass that python can raise."""
        body: list[ast.stmt] = []
        for fname, fty, _pub in e.fields:
            body.append(
                ast.AnnAssign(
                    target=ast.Name(id=fname, ctx=ast.Store()),
                    annotation=self._type_or_object(fty),
                    value=None,
                    simple=1,
                )
            )
        first = e.fields[0][0]
        body.extend(
            ast.parse(
                "def __str__(self):\n"
                f"    return str(self.{first})\n"
                "\n"
                "def cause(self):\n"
                "    # python keeps the exception that was being handled as\n"
                "    # __context__, so a raise inside a handler chains for free.\n"
                "    return self.__cause__ or self.__context__\n"
            ).body
        )
        return ast.ClassDef(
            name=e.name,
            bases=[ast.Name(id="Exception", ctx=ast.Load())],
            keywords=[],
            body=body,
            decorator_list=[ast.Name(id="dataclass", ctx=ast.Load())],
        )

    def translate_struct(self, s: StructDecl) -> ast.ClassDef:
        requested: set[str] = set()
        for attr in s.attributes:
            if attr.name != "derive":
                continue
            requested = {part.strip() for part in attr.args.split(",") if part.strip()}
            unknown = requested - _SUPPORTED_DERIVES
            if unknown:
                raise TranslateError(
                    "derive supports Copy, Debug, Clone, PartialEq, Eq, Hash "
                    "and Ord on every backend; unsupported: "
                    + ", ".join(sorted(unknown)),
                    attr.line,
                    attr.col,
                )
            for trait, attr_set in (
                ("Hash", self._hash_struct_types),
                ("Ord", self._ord_struct_types),
            ):
                if trait not in requested:
                    continue
                bad = [
                    (name, ty)
                    for name, ty, _is_pub in s.fields
                    if getattr(ty, "name", None) != "PhantomData"
                    and getattr(ty, "name", None) not in _ORDERED_FIELD_TYPES
                    and getattr(ty, "name", None) not in attr_set
                ]
                if bad:
                    raise TranslateError(
                        f"#[derive({trait})] requires every field to be "
                        f"{trait}-able; "
                        + ", ".join(
                            f"`{name}` is {getattr(ty, 'name', 'not a scalar')}"
                            for name, ty in bad
                        ),
                        attr.line,
                        attr.col,
                    )
                attr_set.add(s.name)
            if "Copy" in requested:
                self._copy_struct_types.add(s.name)
                bad = [
                    (name, ty)
                    for name, ty, _is_pub in s.fields
                    if getattr(ty, "name", None) != "PhantomData"
                    and getattr(ty, "name", None) not in _COPY_FIELD_TYPES
                    and getattr(ty, "name", None) not in self._copy_struct_types
                ]
                if bad:
                    raise TranslateError(
                        "#[derive(Copy)] requires every field to be Copy; "
                        + ", ".join(
                            f"`{name}` is {getattr(ty, 'name', 'not a scalar')}"
                            for name, ty in bad
                        ),
                        attr.line,
                        attr.col,
                    )
        # A written impl wins over the derive for the same trait: the class
        # body already defines the method, so the generated one must not be
        # added on top of it.
        manual = {
            impl.trait.name
            for impl in self.impl_blocks.get(s.name, [])
            if isinstance(impl.trait, TypeName)
        }
        effective = requested - manual
        if "PartialEq" in manual:
            effective -= {"Eq", "Ord"}
        if "Hash" in manual:
            effective -= {"Hash"}

        decorators: list[ast.expr] = [ast.Name(id="dataclass", ctx=ast.Load())]
        if "Hash" in effective:
            # `@dataclass` makes a struct unhashable because its fields may
            # mutate; a derived Hash says the fields are the hash, in order.
            decorators[0] = ast.Call(
                func=ast.Name(id="dataclass", ctx=ast.Load()),
                args=[],
                keywords=[
                    ast.keyword(arg="unsafe_hash", value=ast.Constant(value=True))
                ],
            )
        body: list[ast.stmt] = []
        if "Ord" in effective and s.fields:
            # Field order is the order: the first pair that differs decides,
            # which is the same lexicographic rule a Rust `derive(Ord)` uses.
            names = [name for name, _ty, _pub in s.fields]
            mine = ", ".join(f"self.{name}" for name in names)
            theirs = ", ".join(f"other.{name}" for name in names)
            if len(names) == 1:
                mine += ","
                theirs += ","
            for method, op in (
                ("__lt__", "<"),
                ("__le__", "<="),
                ("__gt__", ">"),
                ("__ge__", ">="),
            ):
                body.extend(
                    ast.parse(
                        f"def {method}(self, other):\n"
                        f"    if not isinstance(other, {s.name}):\n"
                        f"        return NotImplemented\n"
                        f"    return ({mine}) {op} ({theirs})\n"
                    ).body
                )
        for fname, fty, _pub in s.fields:
            body.append(
                ast.AnnAssign(
                    target=ast.Name(id=fname, ctx=ast.Store()),
                    annotation=self._type_or_object(fty),
                    value=None,
                    simple=1,
                )
            )
        impls = self.impl_blocks.get(s.name, [])
        for impl in impls:
            body.extend(self._impl_methods(impl))
        if "Debug" in manual:
            # The written `fmt` is the `{:?}` text, exactly as the Rust side
            # forwards it through a real `Debug` implementation.
            body.extend(
                ast.parse("def __repr__(self):\n    return self.to_debug()\n").body
            )
        if any(
            isinstance(impl.trait, TypeName) and impl.trait.name == "Iterator"
            for impl in impls
        ):
            body.extend(self._iterator_protocol_methods())
        if not body:
            body = [ast.Pass()]
        return ast.ClassDef(
            name=s.name,
            bases=[],
            keywords=[],
            body=body,
            decorator_list=decorators,
        )

    @staticmethod
    def _iterator_protocol_methods() -> list[ast.stmt]:
        """`__iter__`/`__next__` so a language `Iterator` impl drives `for`."""
        return ast.parse(
            "def __iter__(self):\n"
            "    return self\n"
            "\n"
            "def __next__(self):\n"
            "    _polyglot_option = self.next()\n"
            "    if _polyglot_option.is_none():\n"
            "        raise StopIteration\n"
            "    return _polyglot_option.unwrap()\n"
        ).body

    def _impl_methods(self, impl: ImplBlock) -> list[ast.stmt]:
        previous_impl_type = self._current_impl_type
        self._current_impl_type = self._type_name_of(impl.ty)
        owner = self._type_name_of(impl.ty)
        if owner and any(
            isinstance(item, FnDecl) and item.name == "drop" for item in impl.items
        ):
            self._drop_struct_types.add(owner)
        try:
            methods: list[ast.stmt] = []
            for sub in impl.items:
                if isinstance(sub, FnDecl):
                    methods.append(
                        self.translate_fn(
                            sub,
                            is_method=self._fn_is_method(sub),
                        )
                    )
            methods.extend(self._inherited_defaults(impl, methods))
            trait_name = (
                self._type_name_of(impl.trait) if impl.trait is not None else None
            )
            if trait_name == "IntoIterator" and not any(
                isinstance(m, ast.FunctionDef) and m.name == "__iter__" for m in methods
            ):
                # Python's `for` asks for `__iter__`, while the language
                # protocol names the conversion `into_iter` (Tier 2.3).
                # Bridge the two so `for x in custom` drains the returned
                # iterator instead of failing with "not iterable".
                methods.append(
                    ast.FunctionDef(
                        name="__iter__",
                        args=ast.arguments(
                            posonlyargs=[],
                            args=[ast.arg(arg="self")],
                            vararg=None,
                            kwonlyargs=[],
                            kw_defaults=[],
                            kwarg=None,
                            defaults=[],
                        ),
                        body=[
                            ast.Return(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(id="self", ctx=ast.Load()),
                                        attr="into_iter",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                )
                            )
                        ],
                        decorator_list=[],
                        returns=None,
                        type_comment=None,
                    )
                )
            return methods
        finally:
            self._current_impl_type = previous_impl_type

    @staticmethod
    def _dyn_trait_names(ty) -> tuple[str, ...]:
        """Trait names of a `Box<dyn A + B>` annotation, or an empty tuple."""
        while isinstance(ty, TypeRef):
            ty = ty.inner
        if not isinstance(ty, TypeName) or ty.name != "Box" or len(ty.args) != 1:
            return ()
        inner = ty.args[0]
        if not isinstance(inner, TypeDynTrait) or not inner.bounds:
            return ()
        return tuple(
            bound.name for bound in inner.bounds if isinstance(bound, TypeName)
        )

    @staticmethod
    def _dyn_trait_name(ty) -> str | None:
        """First trait name of a `Box<dyn Trait>` annotation, or None."""
        names = Translator._dyn_trait_names(ty)
        return names[0] if names else None

    @staticmethod
    def _vec_dyn_elem(ty):
        """The `Box<dyn Trait>` element type of a `Vec<Box<dyn Trait>>`, or None."""
        while isinstance(ty, TypeRef):
            ty = ty.inner
        if not isinstance(ty, TypeName) or ty.name != "Vec" or len(ty.args) != 1:
            return None
        if Translator._dyn_trait_name(ty.args[0]) is None:
            return None
        return ty.args[0]

    @staticmethod
    def _vec_dyn_trait(ty) -> str | None:
        """Trait name of a `Vec<Box<dyn Trait>>` annotation, or None."""
        while isinstance(ty, TypeRef):
            ty = ty.inner
        if not isinstance(ty, TypeName) or ty.name != "Vec" or len(ty.args) != 1:
            return None
        return Translator._dyn_trait_name(ty.args[0])

    @staticmethod
    def _box_new_value(node) -> object | None:
        """Inner expression of `Box::new(x)`, or None when it is another call."""
        if not isinstance(node, Call):
            return None
        func = node.func
        if not isinstance(func, Path) or func.segments != ["Box", "new"]:
            return None
        if len(node.args) != 1:
            return None
        return node.args[0]

    @staticmethod
    def _direct_callee_name(func) -> str | None:
        if isinstance(func, Ident):
            return func.name
        if isinstance(func, Path) and len(func.segments) == 1:
            return func.segments[0]
        return None

    #: Constructor and host spellings the language reserves without a
    #: declaration, all of them defined by the runtime namespace.
    _PRELUDE_HOST_NAMES = frozenset(
        {"Some", "None", "Ok", "Err", "drop", "self", "_Option", "_Result"}
    )

    def _host_names(self) -> frozenset[str]:
        """The names the runtime namespace defines, built once per translator."""
        if self._runtime_names is None:
            self._runtime_names = frozenset(_runtime_namespace())
        return self._runtime_names

    def _callee_is_known(self, name: str) -> bool:
        """True when a declaration, a binding or a host name answers `name`.

        `MACRO_MAP` is deliberately absent: `println` there is the spelling of
        the *macro* `println!`, and treating it as a callable is exactly the
        drift that let `println("hi")` reach the interpreter and die there.
        """
        if name in self._declared_names or name in self._call_candidates:
            return True
        if name in self.foreign_fns or name in self._const_fn_bodies:
            return True
        if name in self._PRELUDE_HOST_NAMES or name in self._host_names():
            return True
        return hasattr(builtins, name)

    #: Type names the language itself defines. An unknown annotation is
    #: erased by this lane, so only a near-miss against this vocabulary is a
    #: diagnostic: refusing an arbitrary unknown type would be a semantic
    #: change, not a hint.
    _BUILTIN_TYPES = frozenset(
        {
            "i8",
            "i16",
            "i32",
            "i64",
            "i128",
            "u8",
            "u16",
            "u32",
            "u64",
            "u128",
            "isize",
            "usize",
            "f32",
            "f64",
            "bool",
            "char",
            "String",
            "str",
            "Vec",
            "VecDeque",
            "Option",
            "Result",
            "HashMap",
            "HashSet",
            "BTreeMap",
            "BTreeSet",
            "Box",
            "Rc",
            "Arc",
            "Cell",
            "RefCell",
            "Mutex",
            "RwLock",
            "Sender",
            "Receiver",
            "Self",
        }
    )

    def _check_known_types(self, program: Program) -> None:
        """Refuse a type annotation one edit away from a known type name."""
        from compiler.analysis.names import _walk
        from compiler.core.suggest import banded_distance

        known = self._BUILTIN_TYPES | self._declared_types
        for node in _walk(program):
            if not isinstance(node, TypeName):
                continue
            name = node.name
            if name in known or not name:
                continue
            # A lowercase unknown such as `f65` or an uppercase typo such as
            # `Strng` is worth a hint; an arbitrary external type is not.
            guesses = [
                candidate
                for candidate in known
                if banded_distance(name.lower(), candidate.lower(), 2) <= 2
                and abs(len(candidate) - len(name)) <= 1
            ]
            if not guesses:
                continue
            guesses.sort(key=lambda candidate: (len(candidate), candidate))
            raise TranslateError(
                f"unknown type `{name}`: no declaration or builtin has that name",
                node.line,
                node.col,
                getattr(node, "span", None),
                suggestions=guesses[:3],
                name=name,
            )

    def _check_known_ident(self, node: Ident) -> None:
        """Refuse a value name nothing in the program or the host defines.

        A free call was already refused (R1-5 drift fix); a bare identifier
        `totl` slid through `check` and died at run time with a `NameError`
        that the CLI then re-labelled as E003. The same set the call check
        trusts decides here, so this stays permissive: a name a host module,
        the prelude, a builtin or an `include!` could introduce is not refused.
        """
        name = node.name
        if not self.strict_names:
            return
        if getattr(self, "_skip_ident_check", False) or getattr(
            self, "_in_macro", False
        ):
            return
        if name.startswith(("_method_ref", "_member_ref")):
            # Synthetic receiver names from method-reference lowering.
            return
        if id(node) in self._unresolved_idents:
            # The scope walk answered "no enclosing scope binds this", which is
            # stricter than the program-wide set below: a name that only some
            # *other* function binds is still a mistake here.
            from compiler.core.suggest import did_you_mean

            raise TranslateError(
                f"unknown name `{name}`: no enclosing scope binds it",
                node.line,
                node.col,
                getattr(node, "span", None),
                suggestions=did_you_mean(name, self._call_candidates),
                name=name,
            )
        if (
            name in self._declared_names
            or name in self._call_candidates
            or name in self.foreign_fns
            or name in self._const_fn_bodies
            or name in self._PRELUDE_HOST_NAMES
            or name in self._host_names()
            or name in self._METHOD_HANDLER_NAMES
            or name in _METHOD_REWRITES
            or hasattr(builtins, name)
        ):
            return
        from compiler.core.lexer import KEYWORDS
        from compiler.core.suggest import did_you_mean

        if name in KEYWORDS:
            # A keyword reached the binding pass as if it were a name. Saying so
            # is the whole point: "never declared" sends the reader looking for a
            # declaration that was never allowed.
            raise TranslateError(
                f"`{name}` is a reserved word and cannot be used as a name",
                node.line,
                node.col,
                getattr(node, "span", None),
                suggestions=[],
                name=name,
            )
        guesses = did_you_mean(name, self._call_candidates)
        raise TranslateError(
            f"unknown name `{name}`: the identifier was never declared",
            node.line,
            node.col,
            getattr(node, "span", None),
            suggestions=guesses,
            name=name,
        )

    def _pyo3_new_err(self, node) -> ast.Call | None:
        """`pyo3::exceptions::PyRuntimeError::new_err(m)` becomes an error value.

        PyO3 spells an error as a value and throws it later; `_Error` is the
        same shape (`kind` plus `message`, raised only by `raise`). Without
        this branch the tail emitted a bare `new_err` and the call would have
        been refused, which would make a test fixture that only needs to load
        unparseable on this lane.
        """
        func = node.func
        if not isinstance(func, Path) or len(func.segments) < 2:
            return None
        if func.segments[-1] != "new_err" or len(node.args) != 1:
            return None
        kind = func.segments[-2]
        if kind.startswith("Py") and len(kind) > 2:
            kind = kind[2:]
        return ast.Call(
            func=ast.Name(id="Error", ctx=ast.Load()),
            args=[self.translate_expr(node.args[0]), ast.Constant(value=kind)],
            keywords=[],
        )

    def _require_resolvable_callee(self, func, node) -> None:
        """Refuse a call whose lowered callee is a bare name nothing binds.

        Both `println("hi")` and `std::math::sqrt(4.0)` reach this tail: one is
        a one-segment call, the other a path no branch claims, and both lower
        to `ast.Name`. At run time that name is a `NameError` with no position;
        here it is an E003 carrying the call's span, so `check` and `run` agree
        and neither promises a program the other cannot keep.

        A name starting with `_` passes: those spellings are the compiler's own
        runtime helpers, never reachable from source, and the tail is not the
        place to police them.
        """
        if not isinstance(func, ast.Name):
            return
        host = func.id
        if (
            self._callee_is_known(host)
            or host in self._PRELUDE_HOST_NAMES
            or host.startswith("_")
            or hasattr(builtins, host)
        ):
            return
        written = (
            node.func.name
            if isinstance(node.func, Ident)
            else "::".join(node.func.segments)
        )
        if written == host:
            message = f"unknown function `{host}`: no declaration answers it"
        elif host in self._METHOD_HANDLER_NAMES:
            # `str::concat("a", "b")` is a guess at a method spelled like a
            # path; naming the shape of the fix saves the next reader the
            # search that produced this bug.
            message = (
                f"unknown name `{host}` in `{written}`: `{host}` is a method "
                "of a receiver, not a module member"
            )
        else:
            message = f"unknown name `{host}` in `{written}`: nothing defines it"
        from compiler.core.suggest import did_you_mean

        suggestions = did_you_mean(
            host,
            self._call_candidates | {f"{macro}!" for macro in MACRO_MAP},
        )
        raise TranslateError(
            message,
            node.line,
            node.col,
            getattr(node, "span", None),
            suggestions=suggestions,
            name=host,
        )

    def _lower_to_type(self, node, expected_ty) -> ast.expr:
        """Translate `node` and erase it to `expected_ty` when the type is a
        trait object.

        Every place that knows a declared type goes through this one function:
        `let`, `return`, a call argument, a struct field, an enum payload, an
        indexed assignment and `push`. That is the difference between one seam
        and six (SPEC 10.143).
        """
        while isinstance(expected_ty, TypeRef):
            expected_ty = expected_ty.inner
        expected_ty = self._resolve_alias_type(expected_ty)
        traits = self._dyn_trait_names(expected_ty)
        if traits:
            inner = self._box_new_value(node)
            return (
                self._box_dyn(inner, traits)
                if inner is not None
                else self.translate_expr(node)
            )
        if (
            isinstance(expected_ty, TypeName)
            and expected_ty.name == "Vec"
            and len(expected_ty.args) == 1
        ):
            elem = expected_ty.args[0]
            if self._dyn_trait_name(elem) is not None:
                if isinstance(node, ArrayExpr):
                    return ast.List(
                        elts=[self._lower_to_type(e, elem) for e in node.elems],
                        ctx=ast.Load(),
                    )
                if isinstance(node, RepeatArray):
                    return ast.BinOp(
                        left=ast.List(
                            elts=[self._lower_to_type(node.elem, elem)],
                            ctx=ast.Load(),
                        ),
                        op=ast.Mult(),
                        right=self.translate_expr(node.count),
                    )
        return self.translate_expr(node)

    def _box_dyn(self, value_node, traits: tuple[str, ...]) -> ast.expr:
        value = self.translate_expr(value_node)
        trait_expr: ast.expr
        if len(traits) == 1:
            trait_expr = ast.Name(id=traits[0], ctx=ast.Load())
        else:
            trait_expr = ast.Tuple(
                elts=[ast.Name(id=name, ctx=ast.Load()) for name in traits],
                ctx=ast.Load(),
            )
        return ast.Call(
            func=ast.Name(id="_dyn", ctx=ast.Load()),
            args=[value, trait_expr],
            keywords=[],
        )

    @staticmethod
    def _not_implemented_body(trait: str, method: str) -> list[ast.stmt]:
        """Body of an abstract trait item: name the trait and the method.

        Under dynamic dispatch a missing impl is no longer a compile error, so
        the runtime failure has to carry the identity of what is missing
        (SPEC 10.139).
        """
        return [
            ast.Raise(
                exc=ast.Call(
                    func=ast.Name(id="NotImplementedError", ctx=ast.Load()),
                    args=[ast.Constant(value=f"{trait}::{method} is not implemented")],
                    keywords=[],
                ),
                cause=None,
            )
        ]

    def _inherited_defaults(
        self, impl: ImplBlock, methods: list[ast.stmt]
    ) -> list[ast.stmt]:
        """Default trait methods the `impl` did not override.

        An `impl Greet for P` that defines only `hi` still answers `twice`;
        the trait body is re-bound to the impl target and emitted as a method
        of the same class. Only bodies the trait actually supplies are
        inherited — a declaration without a body stays abstract and is not
        copied, so a missing override still fails at the call site.
        """
        if impl.trait is None:
            return []
        trait_name = self._type_name_of(impl.trait)
        defaults = self.trait_defaults.get(trait_name)
        abstracts = self.trait_abstract.get(trait_name)
        if not defaults and not abstracts:
            return []
        provided = {stmt.name for stmt in methods if isinstance(stmt, ast.FunctionDef)}
        out: list[ast.stmt] = []
        for fn in defaults:
            if fn.name in provided:
                continue
            out.append(self.translate_fn(fn, is_method=True))
        abstract = abstracts or []
        for fn in abstract:
            if fn.name in provided:
                continue
            method = self.translate_fn(fn, is_method=True)
            method.body = self._not_implemented_body(trait_name, fn.name)
            out.append(method)
        return out

    def _fn_is_method(self, fn: FnDecl) -> bool:
        if not fn.params:
            return False
        pat = fn.params[0].pattern
        if isinstance(pat, PatRef):
            pat = pat.inner
        return isinstance(pat, PatIdent) and pat.name == "self"

    # ---- enum --------------------------------------------------------------

    def translate_enum(self, e: EnumDecl) -> ast.ClassDef:
        body: list[ast.stmt] = []
        has_payloads = any(v.fields is not None for v in e.variants)
        for v in e.variants:
            body.append(
                ast.Assign(
                    targets=[
                        ast.Name(
                            id=self._python_identifier(v.name),
                            ctx=ast.Store(),
                        ),
                    ],
                    value=(
                        ast.Call(
                            func=ast.Name(
                                id="_PythonEnumVariant",
                                ctx=ast.Load(),
                            ),
                            args=[ast.Constant(value=v.name)],
                            keywords=[],
                        )
                        if has_payloads
                        else ast.Call(
                            func=ast.Name(id="auto", ctx=ast.Load()),
                            args=[],
                            keywords=[],
                        )
                    ),
                )
            )
        for impl in self.impl_blocks.get(e.name, []):
            body.extend(self._impl_methods(impl))
        if not body:
            body = [ast.Pass()]
        bases: list[ast.expr] = (
            [] if has_payloads else [ast.Name(id="Enum", ctx=ast.Load())]
        )
        return ast.ClassDef(
            name=e.name,
            bases=bases,
            keywords=[],
            body=body,
            decorator_list=[],
        )

    # ---- impl (standalone) -------------------------------------------------

    def translate_impl(self, impl: ImplBlock) -> list[ast.stmt]:
        target = self._type_name_of(impl.ty)
        methods: list[ast.stmt] = self._impl_methods(impl)
        if not methods:
            methods = [ast.Pass()]
        cls = ast.ClassDef(
            name=target,
            bases=[],
            keywords=[],
            body=methods,
            decorator_list=[],
        )
        out: list[ast.stmt] = [cls]
        return out

    def _resolve_alias_type(self, ty: Type | None) -> Type | None:
        """Expand simple ``type Name = Target;`` aliases without recursion loops."""
        seen: set[str] = set()
        while (
            isinstance(ty, TypeName)
            and ty.name in self.type_aliases
            and ty.name not in seen
        ):
            seen.add(ty.name)
            target = self.type_aliases[ty.name]
            params = self.type_alias_params.get(ty.name) or []
            if params and ty.args:
                target = self._substitute_type(
                    target,
                    dict(zip(params, ty.args)),
                )
            ty = target
        return ty

    def _substitute_type(self, ty: Type, mapping: dict[str, Type]) -> Type:
        """Replace type parameters by their arguments in an alias body."""
        if isinstance(ty, TypeName):
            if ty.name in mapping:
                return mapping[ty.name]
            return TypeName(
                ty.line,
                ty.col,
                ty.name,
                [self._substitute_type(arg, mapping) for arg in ty.args],
                span=ty.span,
            )
        if isinstance(ty, TypeRef):
            return TypeRef(
                ty.line,
                ty.col,
                self._substitute_type(ty.inner, mapping),
                ty.mutable,
                span=ty.span,
            )
        if isinstance(ty, TypeSlice):
            return TypeSlice(
                ty.line,
                ty.col,
                self._substitute_type(ty.inner, mapping),
                span=ty.span,
            )
        if isinstance(ty, TypeArray):
            return TypeArray(
                ty.line,
                ty.col,
                self._substitute_type(ty.inner, mapping),
                ty.size,
                span=ty.span,
            )
        if isinstance(ty, TypeTuple):
            return TypeTuple(
                ty.line,
                ty.col,
                [self._substitute_type(elem, mapping) for elem in ty.elems],
                span=ty.span,
            )
        if isinstance(ty, TypeFn):
            return TypeFn(
                ty.line,
                ty.col,
                [self._substitute_type(param, mapping) for param in ty.params],
                None if ty.ret is None else self._substitute_type(ty.ret, mapping),
                span=ty.span,
            )
        return ty

    def _type_name_of(self, ty: Type) -> str:
        ty = self._resolve_alias_type(ty) or ty
        if isinstance(ty, TypeName):
            return ty.name
        if isinstance(ty, TypeRef):
            return self._type_name_of(ty.inner)
        raise TranslateError(
            f"cannot get type name from {type(ty).__name__}",
            getattr(ty, "line", 0),
            getattr(ty, "col", 0),
        )

    def _numeric_type_name(self, ty: Type | None) -> str | None:
        """Return the primitive numeric type name for ``ty``, if any."""
        ty = self._resolve_alias_type(ty)
        if isinstance(ty, TypeRef):
            return self._numeric_type_name(ty.inner)
        if isinstance(ty, TypeName) and ty.name in _PRIMITIVE_NUMERIC_TYPES:
            return ty.name
        return None

    def _binding_type_name(self, ty: Type | None) -> str | None:
        """Return the named type behind a parameter type, if any."""
        ty = self._resolve_alias_type(ty)
        if isinstance(ty, TypeRef):
            return self._binding_type_name(ty.inner)
        if isinstance(ty, TypeName):
            return ty.name
        return None

    def _coerce_numeric(self, value: ast.expr, ty: str) -> ast.expr:
        return ast.Call(
            func=ast.Name(id="_cast", ctx=ast.Load()),
            args=[value, ast.Constant(value=ty)],
            keywords=[],
        )

    @staticmethod
    def _position_args(node) -> list[ast.expr]:
        """Two constants carrying ``line`` and ``col`` for a runtime guard."""
        return [
            ast.Constant(value=getattr(node, "line", None)),
            ast.Constant(value=getattr(node, "col", None)),
        ]

    def _binary_with_op(
        self,
        op: str,
        left: ast.expr,
        right: ast.expr,
    ) -> ast.expr:
        builtin: dict[str, type[ast.operator]] = {
            "+": ast.Add,
            "-": ast.Sub,
            "*": ast.Mult,
        }
        if op in builtin:
            return ast.BinOp(left=left, op=builtin[op](), right=right)
        helper = {"/": "_div", "%": "_mod"}.get(op)
        if helper is not None:
            return ast.Call(
                func=ast.Name(id=helper, ctx=ast.Load()),
                args=[left, right],
                keywords=[],
            )
        raise TranslateError(f"unknown binary op {op}")

    # ---- trait -------------------------------------------------------------

    def translate_trait(self, t: TraitDecl) -> ast.ClassDef:
        body: list[ast.stmt] = []
        self.trait_defaults.setdefault(t.name, [])
        for item in t.items:
            if item.fn is not None:
                if item.fn.body is not None:
                    # A default method keeps its body and is also recorded so
                    # an `impl` that omits it can be completed (SPEC 10.138).
                    self.trait_defaults[t.name].append(item.fn)
                    body.append(self.translate_fn(item.fn, is_method=True))
                    continue
                fn = self.translate_fn(item.fn, is_method=True)
                fn.body = self._not_implemented_body(t.name, item.fn.name)
                body.append(fn)
        if not body:
            body = [ast.Pass()]
        return ast.ClassDef(
            name=t.name,
            bases=[],
            keywords=[],
            body=body,
            decorator_list=[],
        )

    # ---- const / static ----------------------------------------------------

    def translate_const(self, c: ConstDecl) -> ast.Assign:
        value = self.translate_expr(c.value)
        name = c.name
        if c.is_static and c.is_mut:
            slot = f"__static_{c.name}"
            self._static_slots[c.name] = slot
            return ast.Assign(
                targets=[ast.Name(id=slot, ctx=ast.Store())],
                value=ast.Call(
                    func=ast.Name(id="_StaticBox", ctx=ast.Load()),
                    args=[value],
                    keywords=[],
                ),
            )
        return ast.Assign(
            targets=[ast.Name(id=name, ctx=ast.Store())],
            value=value,
        )

    # ---- statements --------------------------------------------------------

    def translate_catch(self, s: CatchBlock) -> ast.Try:
        """`catch { .. } handle e: T { .. }` becomes a python `try`/`except`."""
        caught = s.ty.name if isinstance(s.ty, TypeName) else None
        if caught is None or caught not in self._exception_names:
            raise TranslateError(
                "`handle` must name a declared exception type; "
                f"got `{caught or 'an anonymous type'}`",
                s.line,
                s.col,
            )
        return ast.Try(
            body=self.translate_block_as_body(s.body),
            handlers=[
                ast.ExceptHandler(
                    type=ast.Name(id=caught, ctx=ast.Load()),
                    name=s.name,
                    body=self.translate_block_as_body(s.handler),
                )
            ],
            orelse=[],
            finalbody=[],
        )

    def _translate_guard_let(self, s: GuardLet) -> list[ast.stmt]:
        """`guard let u = value else { ... }` (R1-1).

        The pattern test runs once; the else block must leave the scope, so it
        is lowered as the failing path and the bindings continue on success.
        """
        from backends.errors import GuardError
        from compiler.core.divergence import block_diverges

        if not block_diverges(s.else_block):
            raise GuardError(
                "the else block of `guard` must return, break, continue or panic!",
                s.line,
                s.col,
                getattr(s, "span", None),
            )
        self._validate_pattern_bindings(s.pattern)
        temp_name = f"_polyglot_guard_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        kind = self._option_result_type(s.value) or "Option"
        simple_name: str | None = None
        if isinstance(s.pattern, PatIdent):
            simple_name = s.pattern.name
        elif (
            isinstance(s.pattern, PatEnum)
            and len(s.pattern.args) == 1
            and isinstance(s.pattern.args[0], PatIdent)
            and str(s.pattern.path) in {"Some", "Ok"}
        ):
            simple_name = s.pattern.args[0].name
        if simple_name is not None:
            # `guard let u = opt` unwraps a present value; a plain Option
            # binding is always refutable, so the test is `is_some()`.
            is_ok = "is_some" if kind == "Option" else "is_ok"
            unwrap = "unwrap"
            test: ast.expr = ast.Call(
                func=ast.Attribute(value=subject, attr=is_ok, ctx=ast.Load()),
                args=[],
                keywords=[],
            )
            bindings = {
                simple_name: ast.Call(
                    func=ast.Attribute(value=subject, attr=unwrap, ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            }
        else:
            test, bindings = self._pattern_test_bindings(
                s.pattern,
                subject,
                kind,
            )
            if isinstance(test, ast.Constant) and test.value is True:
                raise GuardError(
                    "`guard let` needs a refutable pattern",
                    s.pattern.line,
                    s.pattern.col,
                    getattr(s, "span", None),
                )
        binding_statements: list[ast.stmt] = [
            ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=value)
            for name, value in bindings.items()
        ]
        for name in bindings:
            self._immutable_bindings.add(name)
        diverge = self.translate_block_as_body(s.else_block)
        return [
            ast.Assign(
                targets=[ast.Name(id=temp_name, ctx=ast.Store())],
                value=self.translate_expr(s.value),
            ),
            ast.If(test=test, body=binding_statements, orelse=diverge),
        ]

    def _translate_guard_cond(self, s: GuardCond) -> list[ast.stmt]:
        """`guard cond else { ... }` (R1-1): the else block is the failing path."""
        from backends.errors import GuardError
        from compiler.core.divergence import block_diverges

        if not block_diverges(s.else_block):
            raise GuardError(
                "the else block of `guard` must return, break, continue or panic!",
                s.line,
                s.col,
                getattr(s, "span", None),
            )
        cond_type = self._known_expr_type(s.cond)
        if cond_type is not None and cond_type.startswith("Option"):
            # An `Option` is an object, and every object is truthy: `not p`
            # would never take the else branch even when `p` is `None`.
            test: ast.expr = ast.Call(
                func=ast.Attribute(
                    value=self.translate_expr(s.cond), attr="is_none", ctx=ast.Load()
                ),
                args=[],
                keywords=[],
            )
        else:
            test = ast.UnaryOp(op=ast.Not(), operand=self.translate_expr(s.cond))
        return [
            ast.If(
                test=test,
                body=self.translate_block_as_body(s.else_block),
                orelse=[],
            )
        ]

    def _translate_label_return(self, expr: Return) -> list[ast.stmt]:
        """Assign the exit value, then break out through the labelled block."""
        target = self._block_label_values.get(expr.label_id or "")
        if target is None:
            raise TranslateError(
                f"unknown labelled block `{expr.label or ''}`", expr.line, expr.col
            )
        result_name, _flag = target
        value: ast.expr = (
            self.translate_expr(expr.value)
            if expr.value is not None
            else ast.Constant(value=None)
        )
        assign = ast.Assign(
            targets=[ast.Name(id=result_name, ctx=ast.Store())], value=value
        )
        return [
            assign,
            *self._break_statements("break", expr.label_id, expr.line, expr.col),
        ]

    def _emit_labeled_block(self, block: Block) -> tuple[list[ast.stmt], str]:
        """Lower a labelled block to setup statements plus a result variable."""
        assert block.label_id is not None
        result_name = f"_polyglot_label_value_{self._temp_counter}"
        self._temp_counter += 1
        flag_name = f"_polyglot_label_break_{self._temp_counter}"
        self._temp_counter += 1
        setup: list[ast.stmt] = [
            ast.Assign(
                targets=[ast.Name(id=result_name, ctx=ast.Store())],
                value=ast.Constant(value=None),
            ),
            ast.Assign(
                targets=[ast.Name(id=flag_name, ctx=ast.Store())],
                value=ast.Constant(value=False),
            ),
        ]
        self._block_label_values[block.label_id] = (result_name, flag_name)
        self._loop_contexts.append((block.label_id, flag_name, None))
        self._loop_scope_depths.append(len(self._drop_scopes))
        self._drop_scopes.append([])
        previous_block_items = self._snapshot_block_items()
        try:
            body: list[ast.stmt] = []
            for stmt in block.stmts:
                body.extend(self.translate_stmt(stmt))
            if isinstance(block.tail, Block):
                self._emit_block_value_into(block.tail, body, result_name)
            elif isinstance(block.tail, (IfExpr, MatchExpr)):
                body.extend(self._value_result_stmts(block.tail, result_name))
            elif block.tail is not None:
                body.append(
                    ast.Assign(
                        targets=[ast.Name(id=result_name, ctx=ast.Store())],
                        value=self.translate_expr(block.tail),
                    )
                )
            body.append(ast.Break())
        finally:
            self._drop_scopes.pop()
            self._loop_scope_depths.pop()
            self._loop_contexts.pop()
            self._block_label_values.pop(block.label_id, None)
            self._restore_block_items(previous_block_items)
        setup.append(ast.While(test=ast.Constant(value=True), body=body, orelse=[]))
        return setup, result_name

    def _emit_block_value_into(
        self, block: Block, body: list[ast.stmt], result_name: str
    ) -> None:
        """Inline a nested block at the tail of a labelled block.

        The nested block may itself contain `return 'outer`, which expands to
        several cleanup statements, so it cannot be lowered as a Python
        expression. Its statements are emitted here directly and the tail, if
        any, is assigned to the labelled block's result slot.
        """
        previous_slots = set(self._slot_bindings)
        previous_immutable = set(self._immutable_bindings)
        previous_numeric = dict(self._numeric_types)
        self._drop_scopes.append([])
        try:
            for stmt in block.stmts:
                body.extend(self.translate_stmt(stmt))
            if isinstance(block.tail, Block):
                self._emit_block_value_into(block.tail, body, result_name)
            elif block.tail is not None:
                body.append(
                    ast.Assign(
                        targets=[ast.Name(id=result_name, ctx=ast.Store())],
                        value=self.translate_expr(block.tail),
                    )
                )
            for name, _line in reversed(self._drop_scopes[-1]):
                body.append(self._scope_drop(name))
        finally:
            self._drop_scopes.pop()
            self._slot_bindings = previous_slots
            self._immutable_bindings = previous_immutable
            self._numeric_types = previous_numeric

    def _translate_let_labeled_block(self, s: LetStmt) -> list[ast.stmt]:
        """Lower `let x = 'name: { ... };` to a one-shot loop with a slot."""
        block = s.value
        assert isinstance(block, Block)
        setup, result_name = self._emit_labeled_block(block)
        rebound = dataclasses.replace(s, value=Ident(s.line, s.col, result_name))
        setup.extend(self.translate_stmt(rebound))
        return setup

    def translate_stmt(self, s: Stmt) -> list[ast.stmt]:
        if isinstance(s, GuardLet):
            return self._translate_guard_let(s)
        if isinstance(s, GuardCond):
            return self._translate_guard_cond(s)
        if isinstance(s, LetStmt):
            shadow_slot = None
            if (
                isinstance(s.pattern, PatIdent)
                and self._shadow_pending_slots
                and s.pattern.name in self._shadow_pending_slots[-1]
            ):
                shadow_slot = self._shadow_pending_slots[-1].pop(s.pattern.name)
            if isinstance(s.value, Block) and s.value.label_id is not None:
                result = self._translate_let_labeled_block(s)
                if shadow_slot is not None:
                    save = ast.Assign(
                        targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                        value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                    )
                    result = [save] + result
                return result
            pattern = s.pattern
            if isinstance(pattern, PatIdent):
                self._note_droppable_binding(pattern.name, s.ty, s.value)
            if (
                isinstance(s.pattern, PatIdent)
                and isinstance(s.value, MethodCall)
                and s.value.method in {"borrow_mut", "get", "lock", "write", "wait"}
            ):
                guards = getattr(self, "_cell_guard_bindings", None)
                if guards is None:
                    guards = set()
                    self._cell_guard_bindings = guards
                guards.add(s.pattern.name)
            if s.else_branch is not None:
                result = self._translate_let_else(s)
                if shadow_slot is not None:
                    save = ast.Assign(
                        targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                        value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                    )
                    result = [save] + result
                return result
            if isinstance(s.pattern, (PatTuple, PatStruct)):
                result = self._translate_destructuring_let(s)
                if shadow_slot is not None:
                    save = ast.Assign(
                        targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                        value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                    )
                    result = [save] + result
                return result
            if isinstance(s.value, MethodCall):
                mutation = self._string_mutation_call(s.value)
                if mutation is not None and mutation[2]:
                    lowered = self._lower_string_mutation(s.value)
                    assert lowered is not None
                    statements, result = lowered
                    if shadow_slot is not None:
                        statements.append(
                            ast.Assign(
                                targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                                value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                            )
                        )
                    statements.append(self.translate_let(s, value_expr=result))
                    return statements
            if s.value is not None and self._block_valued(s.value):
                statements, temp = self._lower_value_position(s.value)
                if shadow_slot is not None:
                    statements.append(
                        ast.Assign(
                            targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                            value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                        )
                    )
                statements.append(self.translate_let(s, value_expr=temp))
                return statements
            if shadow_slot is not None:
                save = ast.Assign(
                    targets=[ast.Name(id=shadow_slot, ctx=ast.Store())],
                    value=ast.Name(id=s.pattern.name, ctx=ast.Load()),
                )
                return [save, self.translate_let(s)]
            return [self.translate_let(s)]
        if isinstance(s, ExprStmt):
            expr = s.expr
            if isinstance(expr, Assign):
                if isinstance(expr.value, Block) and expr.value.label_id is not None:
                    setup, result_name = self._emit_labeled_block(expr.value)
                    setup.append(
                        self._translate_assign_stmt(
                            dataclasses.replace(
                                expr,
                                value=Ident(expr.line, expr.col, result_name),
                            )
                        )
                    )
                    return setup
                return [self._translate_assign_stmt(expr)]
            if isinstance(expr, CompoundAssign):
                return self._translate_compound_assign_stmt(expr)
            if isinstance(expr, MacroCall) and expr.path == "write":
                return [self._translate_write_macro(expr)]
            if isinstance(expr, IfExpr):
                return [self.translate_if_stmt(expr)]
            if isinstance(expr, IfLet):
                return self.translate_if_let_stmt(expr)
            if isinstance(expr, (While, WhileLet, For, Loop)):
                return self._translate_loop_statement(expr)
            if isinstance(expr, MatchExpr):
                return self.translate_match_stmt(expr)
            if isinstance(expr, Yield):
                return [
                    ast.Expr(
                        value=ast.Yield(
                            value=(
                                self.translate_expr(expr.value)
                                if expr.value is not None
                                else None
                            )
                        )
                    )
                ]
            if isinstance(expr, YieldFrom):
                if self._async_fn_depth:
                    return self._translate_async_yield_from(expr)
                return [
                    ast.Expr(value=ast.YieldFrom(value=self.translate_expr(expr.value)))
                ]
            if isinstance(expr, Return):
                if expr.label_id is not None:
                    return self._translate_label_return(expr)
                if expr.value is not None and self._block_valued(expr.value):
                    return self._value_result_stmts(expr.value, None)
                if expr.value is not None:
                    self._check_type_boundary(
                        self._known_expr_type(expr.value),
                        self._return_type_name,
                        expr.line,
                        expr.col,
                        getattr(expr.value, "span", None),
                    )
                returned: ast.expr | None = (
                    self._lower_to_type(expr.value, self._return_type)
                    if expr.value is not None and self._return_type is not None
                    else self.translate_opt_expr(expr.value)
                )
                return [
                    *self._err_return_statements(expr.value),
                    ast.Return(
                        value=self._coerce_return_value(returned),
                    ),
                ]
            if isinstance(expr, Break):
                return self._break_statements("break", expr.label, expr.line, expr.col)
            if isinstance(expr, Continue):
                return self._break_statements(
                    "continue", expr.label, expr.line, expr.col
                )
            if isinstance(expr, Block):
                if expr.label_id is not None:
                    setup, _result = self._emit_labeled_block(expr)
                    return setup
                return self.translate_block_as_body(expr)
            if isinstance(expr, MethodCall):
                lowered = self._lower_string_mutation(expr)
                if lowered is not None:
                    statements, _ = lowered
                    return statements
            return [ast.Expr(value=self.translate_expr(expr))]
        if isinstance(s, CatchBlock):
            return [self.translate_catch(s)]
        if isinstance(s, ItemStmt):
            # The class is emitted here and every later statement in the block
            # may name it, so the registries learn it now.
            self._register_block_item(s.item)
            return self.translate_item(s.item)
        raise TranslateError(
            f"unsupported statement {type(s).__name__}",
            getattr(s, "line", 0),
            getattr(s, "col", 0),
        )

    def _translate_write_macro(self, macro: MacroCall) -> ast.AugAssign:
        if not isinstance(macro.args, list) or len(macro.args) < 2:
            raise TranslateError(
                "write! expects a mutable string and format string",
                macro.line,
                macro.col,
            )
        target_expr = macro.args[0]
        if isinstance(target_expr, Unary) and target_expr.op in ("&", "&mut"):
            target_expr = target_expr.operand
        if not isinstance(target_expr, Ident):
            raise TranslateError(
                "write! target must be an identifier",
                macro.line,
                macro.col,
            )
        format_value = self.translate_expr(macro.args[1])
        values = [self.translate_expr(arg) for arg in macro.args[2:]]
        if values:
            format_value = ast.Call(
                func=ast.Attribute(
                    value=format_value,
                    attr="format",
                    ctx=ast.Load(),
                ),
                args=values,
                keywords=[],
            )
        return ast.AugAssign(
            target=ast.Name(id=target_expr.name, ctx=ast.Store()),
            op=ast.Add(),
            value=format_value,
        )

    def _check_self_field_mutation(self, target, line: int, col: int) -> None:
        """Reject `self.field = ...` inside a `&self` method.

        The Python class is a plain object, so without this check the write
        silently succeeds locally while the native backend fails to compile.
        """
        if getattr(self, "_self_receiver_mutable", True):
            return
        if (
            isinstance(target, Field)
            and isinstance(target.receiver, Ident)
            and target.receiver.name == "self"
        ):
            raise TranslateError(
                f"cannot mutate `self.{target.name}` through an `&self` receiver; "
                "declare the method on `&mut self`",
                line,
                col,
            )

    def _translate_assign_stmt(self, e: Assign) -> ast.stmt:
        self._check_self_field_mutation(e.target, e.line, e.col)
        if isinstance(e.target, Ident) and id(e.target) in self._unresolved_idents:
            from compiler.core.suggest import did_you_mean

            raise TranslateError(
                f"unknown name `{e.target.name}`: no enclosing scope binds it",
                e.target.line,
                e.target.col,
                getattr(e.target, "span", None),
                suggestions=did_you_mean(e.target.name, self._call_candidates),
                name=e.target.name,
            )
        if isinstance(e.target, Ident) and e.target.name in self._immutable_bindings:
            raise TranslateError(
                f"cannot assign to immutable binding `{e.target.name}`; "
                f"declare it with `let mut`",
                e.line,
                e.col,
            )
        value = self.translate_expr(e.value)
        if isinstance(e.target, Ident) and e.target.name in self._cell_bindings:
            return ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id=e.target.name, ctx=ast.Load()),
                        attr="set",
                        ctx=ast.Load(),
                    ),
                    args=[value],
                    keywords=[],
                )
            )
        if isinstance(e.target, Unary) and e.target.op == "*":
            if not self._is_map_slot_expr(e.target.operand):
                operand = e.target.operand
                if (
                    isinstance(operand, Ident)
                    and operand.name not in self._reference_bindings
                    and operand.name not in self._cell_bindings
                    and operand.name not in getattr(self, "_cell_guard_bindings", ())
                ):
                    raise TranslateError(
                        "dereference assignment target is not a mutable map slot",
                        e.line,
                        e.col,
                    )
                target_expr = (
                    ast.Name(id=operand.name, ctx=ast.Load())
                    if isinstance(operand, Ident)
                    and operand.name in self._cell_bindings
                    else self.translate_expr(operand)
                )
                return ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="_deref_store", ctx=ast.Load()),
                        args=[target_expr, value],
                        keywords=[],
                    )
                )
            return ast.Expr(
                value=ast.Call(
                    func=ast.Name(id="_map_slot_set", ctx=ast.Load()),
                    args=[self.translate_expr(e.target.operand), value],
                    keywords=[],
                ),
            )
        if isinstance(e.target, Ident) and e.target.name in self._numeric_types:
            self._check_type_boundary(
                self._known_expr_type(e.value),
                self._numeric_types[e.target.name],
                e.line,
                e.col,
                getattr(e, "span", None),
            )
            value = self._coerce_numeric(
                value,
                self._numeric_types[e.target.name],
            )
        if isinstance(e.target, Index) and not isinstance(e.target.index, Range):
            elem = (
                self._vec_dyn_bindings.get(e.target.receiver.name)
                if isinstance(e.target.receiver, Ident)
                else None
            )
            if elem is not None:
                value = self._lower_to_type(e.value, elem)
            self._check_type_boundary(
                self._known_expr_type(e.target.index),
                "usize",
                e.target.index.line,
                e.target.index.col,
                getattr(e.target.index, "span", None),
            )
            return ast.Expr(
                value=ast.Call(
                    func=ast.Name(id="_at_mut", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.target.receiver),
                        self.translate_expr(e.target.index),
                        value,
                        *self._position_args(e.target),
                    ],
                    keywords=[],
                )
            )
        target = self._translate_lvalue(e.target)
        return ast.Assign(targets=[target], value=value)

    @staticmethod
    def _assign_temp(name: str, value: ast.expr) -> ast.Assign:
        return ast.Assign(
            targets=[ast.Name(id=name, ctx=ast.Store())],
            value=value,
        )

    def _translate_compound_assign_stmt(
        self,
        e: CompoundAssign,
    ) -> list[ast.stmt]:
        self._check_self_field_mutation(e.target, e.line, e.col)
        if isinstance(e.target, Ident) and e.target.name in self._immutable_bindings:
            raise TranslateError(
                f"cannot assign to immutable binding `{e.target.name}`; "
                f"declare it with `let mut`",
                e.line,
                e.col,
            )
        value = self.translate_expr(e.value)
        op_map: dict[str, type[ast.operator]] = {
            "+=": ast.Add,
            "-=": ast.Sub,
            "*=": ast.Mult,
            "/=": ast.Div,
            "%=": ast.Mod,
        }
        if e.op not in op_map:
            raise TranslateError(
                f"unsupported compound assign op {e.op!r}",
                e.line,
                e.col,
            )
        if isinstance(e.target, Unary) and e.target.op == "*":
            if not self._is_map_slot_expr(e.target.operand):
                operand = e.target.operand
                if (
                    isinstance(operand, Ident)
                    and operand.name not in self._reference_bindings
                    and operand.name not in self._cell_bindings
                    and operand.name not in getattr(self, "_cell_guard_bindings", ())
                ):
                    raise TranslateError(
                        "dereference assignment target is not a mutable map slot",
                        e.line,
                        e.col,
                    )
                target_expr = (
                    ast.Name(id=operand.name, ctx=ast.Load())
                    if isinstance(operand, Ident)
                    and operand.name in self._cell_bindings
                    else self.translate_expr(operand)
                )
                return [
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Name(id="_deref_store", ctx=ast.Load()),
                            args=[target_expr, value],
                            keywords=[],
                        )
                    )
                ]
            return [
                ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="_map_slot_aug", ctx=ast.Load()),
                        args=[
                            self.translate_expr(e.target.operand),
                            value,
                            ast.Constant(value=e.op[0]),
                        ],
                        keywords=[],
                    ),
                )
            ]
        if isinstance(e.target, Index) and not isinstance(e.target.index, Range):
            self._check_type_boundary(
                self._known_expr_type(e.target.index),
                "usize",
                e.target.index.line,
                e.target.index.col,
                getattr(e.target.index, "span", None),
            )
            base = f"_polyglot_index_assign_{self._temp_counter}"
            self._temp_counter += 1
            container_name = f"{base}_container"
            index_name = f"{base}_index"
            current = ast.Call(
                func=ast.Name(id="_at", ctx=ast.Load()),
                args=[
                    ast.Name(id=container_name, ctx=ast.Load()),
                    ast.Name(id=index_name, ctx=ast.Load()),
                    *self._position_args(e.target),
                ],
                keywords=[],
            )
            combined = self._binary_with_op(e.op[0], current, value)
            return [
                self._assign_temp(
                    container_name, self.translate_expr(e.target.receiver)
                ),
                self._assign_temp(index_name, self.translate_expr(e.target.index)),
                self._assign_temp(base, combined),
                ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="_at_mut", ctx=ast.Load()),
                        args=[
                            ast.Name(id=container_name, ctx=ast.Load()),
                            ast.Name(id=index_name, ctx=ast.Load()),
                            ast.Name(id=base, ctx=ast.Load()),
                            *self._position_args(e.target),
                        ],
                        keywords=[],
                    ),
                ),
            ]
        if isinstance(e.target, Ident) and e.target.name in self._cell_bindings:
            read = ast.Call(
                func=ast.Name(id="_cell_read", ctx=ast.Load()),
                args=[ast.Name(id=e.target.name, ctx=ast.Load())],
                keywords=[],
            )
            combined = ast.BinOp(left=read, op=op_map[e.op](), right=value)
            return [
                ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(id=e.target.name, ctx=ast.Load()),
                            attr="set",
                            ctx=ast.Load(),
                        ),
                        args=[combined],
                        keywords=[],
                    )
                )
            ]
        if isinstance(e.target, Ident) and e.target.name in self._numeric_types:
            combined = self._binary_with_op(
                e.op[0],
                ast.Name(id=e.target.name, ctx=ast.Load()),
                value,
            )
            return [
                ast.Assign(
                    targets=[ast.Name(id=e.target.name, ctx=ast.Store())],
                    value=self._coerce_numeric(
                        combined,
                        self._numeric_types[e.target.name],
                    ),
                )
            ]
        target = self._translate_lvalue(e.target)
        return [ast.AugAssign(target=target, op=op_map[e.op](), value=value)]

    def translate_block_as_body(self, block: Block) -> list[ast.stmt]:
        # A nested block gets its own scope: a `let` inside it must not leak
        # its slot/immutability/numeric type back to the enclosing block.
        previous_slots = set(self._slot_bindings)
        previous_immutable = set(self._immutable_bindings)
        previous_numeric = dict(self._numeric_types)
        previous_block_items = self._snapshot_block_items()
        shadowed = self._block_shadowed_names(block)
        self._drop_scopes.append([])
        self._visible_names.append(set())
        self._shadow_pending_slots.append({name: slot for name, slot in shadowed})
        err_frame = False
        try:
            head, deferred, err_deferred = self._split_defer_stmts(block.stmts)
            if err_deferred:
                self._err_defer_frames.append(err_deferred)
                err_frame = True
            body: list[ast.stmt] = []
            for stmt in head:
                body.extend(self.translate_stmt(stmt))
            inner: list[ast.stmt] = []
            for stmt in block.stmts[len(head) :]:
                if isinstance(stmt, (DeferStmt, ErrDeferStmt)):
                    continue
                inner.extend(self.translate_stmt(stmt))
            if block.tail is not None:
                tail = block.tail
                if isinstance(tail, MatchExpr):
                    inner.extend(self.translate_match_stmt(tail))
                elif isinstance(tail, IfExpr):
                    inner.append(self.translate_if_stmt(tail))
                elif isinstance(tail, Block):
                    inner.extend(self.translate_block_as_body(tail))
                elif isinstance(tail, MethodCall):
                    lowered = self._lower_string_mutation(tail)
                    if lowered is not None:
                        statements, result = lowered
                        inner.extend(statements)
                        inner.append(ast.Expr(value=result))
                    else:
                        inner.append(ast.Expr(value=self.translate_expr(tail)))
                else:
                    inner.append(ast.Expr(value=self.translate_expr(tail)))
            # A block's own bindings drop at its exit, innermost last, in
            # reverse declaration order. `_runtime_drop` is idempotent, so a
            # value already moved or dropped elsewhere is skipped there.
            for name, _line in reversed(self._drop_scopes[-1]):
                inner.append(self._scope_drop(name))
            if deferred or err_deferred:
                # `defer`/`errdefer` are exit paths of this scope, so the
                # remainder of the block is wrapped the way the IR lane wraps
                # it: `finally` for `defer`, an `Err` handler for `errdefer`.
                body.append(self._defer_exit(inner, deferred, err_deferred))
            else:
                body.extend(inner)
            if not body:
                body = [ast.Pass()]
        finally:
            if err_frame:
                self._err_defer_frames.pop()
            self._drop_scopes.pop()
            self._visible_names.pop()
            self._shadow_pending_slots.pop()
            self._slot_bindings = previous_slots
            self._immutable_bindings = previous_immutable
            self._numeric_types = previous_numeric
            self._restore_block_items(previous_block_items)
        if shadowed:
            restores = [
                ast.Assign(
                    targets=[ast.Name(id=name, ctx=ast.Store())],
                    value=ast.Name(id=slot, ctx=ast.Load()),
                )
                for name, slot in reversed(shadowed)
            ]
            body = [ast.Try(body=body, handlers=[], orelse=[], finalbody=restores)]
        return body

    @staticmethod
    def _split_defer_stmts(
        stmts: list[Stmt],
    ) -> tuple[list[Stmt], list[DeferStmt], list[ErrDeferStmt]]:
        """Split a block at its first `defer`/`errdefer`.

        A `defer` is registered where it is written, so statements before the
        first marker leave the scope without running it; everything after the
        marker is the piece an exit path has to unwind through.
        """
        for index, stmt in enumerate(stmts):
            if isinstance(stmt, (DeferStmt, ErrDeferStmt)):
                deferred: list[DeferStmt] = []
                err_deferred: list[ErrDeferStmt] = []
                for later in stmts[index:]:
                    if isinstance(later, DeferStmt):
                        deferred.append(later)
                    elif isinstance(later, ErrDeferStmt):
                        err_deferred.append(later)
                return stmts[:index], deferred, err_deferred
        return list(stmts), [], []

    def _defer_body_stmts(self, stmt: DeferStmt | ErrDeferStmt) -> list[ast.stmt]:
        """Translate the payload of a `defer`, never the marker itself."""
        body = stmt.body
        if isinstance(body, Block):
            return self.translate_block_as_body(body)
        if not isinstance(body, ExprStmt):
            body = ExprStmt(
                getattr(body, "line", stmt.line),
                getattr(body, "col", stmt.col),
                body,
            )
        return self.translate_stmt(body)

    def _defer_exit(
        self,
        inner: list[ast.stmt],
        deferred: list[DeferStmt],
        err_deferred: list[ErrDeferStmt],
    ) -> ast.Try:
        """Wrap a block remainder so its deferred cleanup always runs.

        `defer` runs on every scope exit — normal completion, `return`, `?`,
        `break`, `continue`, and an escaping exception — which is exactly what
        CPython's `finally` guarantees. `errdefer` runs only when the frame
        leaves through an `Err`, which the reference lane carries as
        `_ResultErrSentinel`.
        """
        handlers: list[ast.ExceptHandler] = []
        if err_deferred:
            cleanup: list[ast.stmt] = []
            for stmt in reversed(err_deferred):
                cleanup.extend(self._defer_body_stmts(stmt))
            cleanup.append(ast.Raise(exc=None, cause=None))
            handlers.append(
                ast.ExceptHandler(
                    type=ast.Name(id="_ResultErrSentinel", ctx=ast.Load()),
                    name=None,
                    body=cleanup,
                )
            )
        finalbody: list[ast.stmt] = []
        for stmt in reversed(deferred):
            finalbody.extend(self._defer_body_stmts(stmt))
        return ast.Try(
            body=inner or [ast.Pass()],
            handlers=handlers,
            orelse=[],
            finalbody=finalbody,
        )

    @staticmethod
    def _is_err_expression(value: Expr | None) -> bool:
        """Whether `value` is written as `Err(..)` / `Result::Err(..)`."""
        if isinstance(value, ResultErr):
            return True
        if not isinstance(value, Call):
            return False
        func = value.func
        if isinstance(func, Ident):
            return func.name == "Err"
        if isinstance(func, Path):
            return bool(func.segments) and func.segments[-1] == "Err"
        return False

    def _err_return_statements(self, value: Expr | None) -> list[ast.stmt]:
        """`errdefer` cleanup for an explicit `return Err(..)`.

        A `?` leaves the scope through `_ResultErrSentinel`, which the block's
        handler catches. A written-out `return Err(..)` is an ordinary return,
        so the enclosing scopes' `errdefer` markers have to run here instead.
        """
        if not self._is_err_expression(value):
            return []
        statements: list[ast.stmt] = []
        for frame in reversed(self._err_defer_frames):
            for stmt in reversed(frame):
                statements.extend(self._defer_body_stmts(stmt))
        return statements

    @contextlib.contextmanager
    def _pattern_scope(self, names: list[str] | set[str]):
        """Expose pattern bindings to nested blocks without leaking them out.

        The bindings a `match` arm, `if let` or a `for` target introduce live in
        the arm's scope, but a `let` inside the body may shadow one of them and
        then needs the same save/restore a plain block gets.
        """
        self._visible_names.append(set(names))
        try:
            yield
        finally:
            self._visible_names.pop()

    def _shadow_slots(self, names: list[str]) -> list[tuple[str, str]]:
        """Fresh slots for the `names` that overwrite a binding still in scope."""
        outer: set[str] = set()
        for frame in self._visible_names:
            outer |= frame
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for name in names:
            if name in seen or name not in outer:
                continue
            if name in self._static_slots or name in self._cell_bindings:
                continue
            seen.add(name)
            self._shadow_counter += 1
            found.append((name, f"_pl_sh{self._shadow_counter}"))
        return found

    def _for_pattern_names(self, pattern: object) -> list[str]:
        """Every name a `for` target binds."""
        if isinstance(pattern, PatIdent):
            return [pattern.name]
        if isinstance(pattern, PatTuple):
            names: list[str] = []
            for element in pattern.elems:
                names.extend(self._for_pattern_names(element))
            return names
        return []

    def _loop_with_restores(self, names: list[str], loop: ast.stmt) -> ast.stmt:
        """A loop that puts a shadowed outer binding back when it ends.

        A `for` target or a `while let` binding lives for the loop, not for the
        function: `for v in ..` must not change what `v` means afterwards. The
        restore is a `finally`, so `break` and a raised error take the same path.
        """
        shadowed = self._shadow_slots(names)
        if not shadowed:
            return loop
        wrapped = self._shadowed_block_body(shadowed, [loop])
        if len(wrapped) == 1:
            return wrapped[0]
        return ast.If(test=ast.Constant(value=True), body=wrapped, orelse=[])

    def _block_shadowed_names(self, block: Block) -> list[tuple[str, str]]:
        """Bindings this block introduces over a name the enclosing scope owns.

        Python keeps one namespace per function, so `let x` inside a block would
        overwrite the outer `x` and the rest of the function would read the
        inner value. The block saves the outer value first and puts it back at
        exit — including on `break`, `continue` and `return`, which is why the
        restore lives in a `finally`.
        """
        outer: set[str] = set()
        for frame in self._visible_names:
            outer |= frame
        if not outer:
            return []
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for stmt in block.stmts:
            pattern = getattr(stmt, "pattern", None)
            if not isinstance(stmt, LetStmt) or not isinstance(pattern, PatIdent):
                continue
            name = pattern.name
            if name in seen or name not in outer:
                continue
            # A static slot and a closure cell are storage, not a local name:
            # assigning the saved value back would bypass the cell protocol.
            if name in self._static_slots or name in self._cell_bindings:
                continue
            seen.add(name)
            self._shadow_counter += 1
            found.append((name, f"_pl_sh{self._shadow_counter}"))
        return found

    def _shadowed_block_body(
        self, shadowed: list[tuple[str, str]], body: list[ast.stmt]
    ) -> list[ast.stmt]:
        """Save a shadowed binding's outer value and restore it at block exit."""
        if not shadowed:
            return body
        saves = [
            ast.Assign(
                targets=[ast.Name(id=slot, ctx=ast.Store())],
                value=ast.Name(id=name, ctx=ast.Load()),
            )
            for name, slot in shadowed
        ]
        restores = [
            ast.Assign(
                targets=[ast.Name(id=name, ctx=ast.Store())],
                value=ast.Name(id=slot, ctx=ast.Load()),
            )
            for name, slot in reversed(shadowed)
        ]
        return saves + [
            ast.Try(
                body=body,
                handlers=[],
                orelse=[],
                finalbody=restores,
            )
        ]

    def _scope_drop(self, name: str) -> ast.stmt:
        return ast.Expr(
            value=ast.Call(
                func=ast.Name(id="_scope_drop", ctx=ast.Load()),
                args=[ast.Name(id=name, ctx=ast.Load())],
                keywords=[],
            )
        )

    def _scope_drop_statements(
        self, from_depth: int, before_line: int
    ) -> list[ast.stmt]:
        """Drops for every open scope at or below `from_depth`.

        Used by `break`/`continue`: the bindings those scopes own are live at
        the jump, and Rust drops them there. A binding declared after the jump
        cannot be live, so its declaration line filters it out.
        """
        statements: list[ast.stmt] = []
        for scope in reversed(self._drop_scopes[from_depth:]):
            for name, line in reversed(scope):
                if line and before_line and line >= before_line:
                    continue
                statements.append(self._scope_drop(name))
        return statements

    def _note_droppable_binding(
        self, name: str, annotation: Type | None, value: Expr | None
    ) -> None:
        if not self._drop_scopes:
            return
        droppable = False
        if (
            (
                isinstance(annotation, TypeName)
                and annotation.name in self._drop_struct_types
            )
            or (
                isinstance(value, StructLiteral)
                and value.path.split("::")[-1] in self._drop_struct_types
            )
            or isinstance(value, Ident)
            and self._binding_is_droppable(value.name)
        ):
            droppable = True
        elif (
            isinstance(value, MethodCall)
            and value.method == "clone"
            and isinstance(value.receiver, Ident)
        ):
            droppable = self._binding_is_droppable(value.receiver.name)
        if droppable:
            self._drop_scopes[-1].append(
                (name, getattr(annotation, "line", 0) or getattr(value, "line", 0))
            )

    def _binding_is_droppable(self, name: str) -> bool:
        return any(name == held for scope in self._drop_scopes for held, _ in scope)

    def _binding_type_with_nested(self, ty: TypeName) -> str:
        """Encode a TypeName preserving nested collection kinds (one level)."""
        resolved = self._resolve_alias_type(ty)
        if isinstance(resolved, TypeName):
            ty = resolved
        if ty.name == "BTreeSet":
            # The python lane has one ordered-agnostic set: a `BTreeSet` is the
            # same `set` as a `HashSet`, so the binding type is normalised here
            # and every set method below reaches the same lowering.
            return "HashSet"
        if ty.name in {"HashMap", "BTreeMap"} and len(ty.args) >= 2:
            value_ty = ty.args[1]
            if isinstance(value_ty, TypeName) and value_ty.name in {
                "HashMap",
                "BTreeMap",
                "HashSet",
                "Vec",
            }:
                return f"{ty.name}:{value_ty.name}"
        return ty.name

    def _map_value_type_name(self, ty: Type | None) -> str | None:
        """Return V for a HashMap<K, V> / BTreeMap<K, V> annotation."""
        ty = self._resolve_alias_type(ty)
        if isinstance(ty, TypeRef):
            return self._map_value_type_name(ty.inner)
        if not isinstance(ty, TypeName):
            return None
        if ty.name not in {"HashMap", "BTreeMap"} or len(ty.args) < 2:
            return None
        value = ty.args[1]
        if isinstance(value, TypeRef):
            value = value.inner
        return value.name if isinstance(value, TypeName) else None

    def _check_map_key(self, ty: Type | None, line: int, col: int) -> None:
        """A `HashMap<K, V>` key must be Hash + Eq, exactly as in Rust.

        The python lane keys a dict by the dataclass, so a struct without a
        derived `Hash` compiled fine and died at `m.insert` with
        `unhashable type` and no position. Refuse it at the annotation.
        """
        resolved = self._resolve_alias_type(ty) if ty is not None else None
        if not isinstance(resolved, TypeName) or resolved.name not in {
            "HashMap",
            "BTreeMap",
        }:
            return
        if len(resolved.args) < 2:
            return
        key = resolved.args[0]
        if isinstance(key, TypeRef):
            key = key.inner
        if not isinstance(key, TypeName) or key.name not in self.struct_names:
            return
        traits = self._declared_traits.get(key.name, set())
        if "Hash" in traits and ("Eq" in traits or "PartialEq" in traits):
            return
        if "Hash" in self._manual_traits.get(key.name, set()):
            raise TraitBoundError(
                f"`{key.name}` cannot be a map key: a hand-written `impl Hash` "
                "does not give the lane a hash",
                line,
                col,
                f"write `#[derive(PartialEq, Eq, Hash)]` on `struct {key.name}` "
                "instead of an `impl Hash` body",
            )
        raise TraitBoundError(
            f"`{key.name}` cannot be a map key: a key needs `Hash` + `Eq`, and "
            f"`{key.name}` derives no hash",
            line,
            col,
            f"add `#[derive(PartialEq, Eq, Hash)]` to `struct {key.name}`; "
            "both `HashMap` and `BTreeMap` key the same way on this lane",
        )

    def translate_let(
        self, s: LetStmt, *, value_expr: ast.expr | None = None
    ) -> ast.stmt:
        if not isinstance(s.pattern, PatIdent):
            raise TranslateError(
                f"unsupported let pattern {type(s.pattern).__name__}",
                s.line,
                s.col,
            )
        target = ast.Name(id=s.pattern.name, ctx=ast.Store())
        self._visible_names[-1].add(s.pattern.name)
        if s.mutable or s.pattern.mutable:
            self._immutable_bindings.discard(s.pattern.name)
        else:
            self._immutable_bindings.add(s.pattern.name)
        numeric_type = self._numeric_type_name(s.ty)
        # `let r: &mut i64 = &mut p.x;` holds a reference proxy. Casting it to
        # i64 here would call int(proxy) and detach it from the place.
        is_reference_binding = isinstance(s.ty, TypeRef)
        if is_reference_binding:
            self._reference_bindings.add(s.pattern.name)
        else:
            self._reference_bindings.discard(s.pattern.name)
        inferred_type = self._known_expr_type(s.value) if s.value is not None else None
        self._check_map_key(s.ty, s.line, s.col)
        self._check_type_boundary(
            inferred_type,
            None if self._dyn_trait_name(s.ty) else self._binding_type_name(s.ty),
            s.line,
            s.col,
            getattr(s.value, "span", None) or getattr(s, "span", None),
        )
        if numeric_type is None and inferred_type in _PRIMITIVE_NUMERIC_TYPES:
            numeric_type = inferred_type
        # A string binding is remembered for the method check: the annotation
        # path already lands in `_binding_types`, the inferred one does not.
        if s.ty is None and (
            inferred_type in {"str", "String"}
            or (isinstance(s.value, Ident) and s.value.name in self._string_bindings)
        ):
            self._string_bindings.add(s.pattern.name)
        else:
            self._string_bindings.discard(s.pattern.name)
        if numeric_type is not None and not is_reference_binding:
            self._numeric_types[s.pattern.name] = numeric_type
        else:
            self._numeric_types.pop(s.pattern.name, None)
        if s.value is None:
            return ast.AnnAssign(
                target=target,
                annotation=self._type_or_object(s.ty),
                value=None,
                simple=1,
            )
        lane_ty = self._resolve_alias_type(s.ty) if s.ty is not None else None
        previous_hint = self._lane_hint
        if isinstance(lane_ty, TypeVector):
            elem = lane_ty.elem.name if isinstance(lane_ty.elem, TypeName) else ""
            self._lane_hint = ("Vector", self._lane_count(lane_ty.size), elem)
        elif isinstance(lane_ty, TypeMask):
            self._lane_hint = ("Mask", self._lane_count(lane_ty.size), None)
        else:
            self._lane_hint = None
        try:
            value = (
                value_expr
                if value_expr is not None
                else self._lower_to_type(s.value, s.ty)
            )
        finally:
            self._lane_hint = previous_hint
        vec_elem = self._vec_dyn_elem(s.ty)
        if vec_elem is not None:
            self._vec_dyn_bindings[s.pattern.name] = vec_elem
        mut_tuple = (s.mutable or s.pattern.mutable) and isinstance(
            self._resolve_alias_type(s.ty), TypeTuple
        )
        if mut_tuple:
            # A tuple has no writable fields; a `mut` tuple is lowered to a
            # list so `p.0 = x` keeps working (SPEC 10.141).
            value = ast.Call(
                func=ast.Name(id="list", ctx=ast.Load()), args=[value], keywords=[]
            )
        if numeric_type is not None and not is_reference_binding:
            value = self._coerce_numeric(value, numeric_type)
        binding_type = (
            self._binding_type_with_nested(s.ty)
            if isinstance(s.ty, TypeName)
            else self._expr_variant_type(s.value)
        )
        # A scalar literal bound to a collection annotation compiles and then
        # fails on the first method call, far from the mistake. Reject it here
        # where the annotation still names the intent.
        if binding_type in _COLLECTION_ANNOTATIONS and isinstance(
            s.value, (LitInt, LitFloat)
        ):
            literal = "integer literal" if isinstance(s.value, LitInt) else "f64"
            raise LiteralTypeError(
                literal,
                binding_type,
                s.line,
                s.col,
                getattr(s.value, "span", None),
            )
        if (
            binding_type is None
            and s.value is not None
            and self._is_iterator_expr(s.value)
        ):
            binding_type = "Iterator"
        if binding_type is None and s.value is not None:
            # `let s = Stack::new();` has no annotation, but knowing the struct
            # type lets later method calls resolve as user methods instead of
            # falling back to built-in collection rewrites.
            binding_type = self._expr_struct_type(s.value)
        if binding_type is None and s.value is not None and self._is_vec_expr(s.value):
            binding_type = "Vec"
        if binding_type in {"Option", "Result", "HashMap"} or binding_type is not None:
            self._binding_types[s.pattern.name] = binding_type
        unit_name = getattr(s.ty, "unit", None) if s.ty is not None else None
        if unit_name is None and isinstance(s.value, (LitInt, LitFloat)):
            unit_name = s.value.unit
        if unit_name and isinstance(s.pattern, PatIdent):
            self._binding_units[s.pattern.name] = unit_name
        if binding_type in self._copy_struct_types and not isinstance(
            s.value, StructLiteral
        ):
            value = ast.Call(
                func=ast.Name(id="_polyglot_copy", ctx=ast.Load()),
                args=[value],
                keywords=[],
            )
        map_value_type = self._map_value_type_name(s.ty)
        if map_value_type is not None:
            self._map_value_types[s.pattern.name] = map_value_type
        else:
            self._map_value_types.pop(s.pattern.name, None)
        # `let s: Option<S>` keeps the payload name: a later `s?.x` field step
        # must be checked against `S`, and the binding type only says "Option".
        option_value_type = self._option_value_type_name(s.ty)
        if option_value_type is None and isinstance(s.value, OptionSome):
            # `let s = Some(S { .. })` names the payload in the value itself, so
            # the annotation is not the only way a chain learns its struct.
            option_value_type = self._known_expr_type(s.value.value)
        if option_value_type is not None:
            self._option_value_types[s.pattern.name] = option_value_type
        else:
            self._option_value_types.pop(s.pattern.name, None)
        if self._is_map_slot_expr(s.value):
            self._slot_bindings.add(s.pattern.name)
        else:
            self._slot_bindings.discard(s.pattern.name)
        if (
            s.pattern.name in self._address_taken
            and not is_reference_binding
            and (
                numeric_type is not None
                or isinstance(s.value, (LitInt, LitFloat, LitBool))
            )
        ):
            self._cell_bindings.add(s.pattern.name)
            value = ast.Call(
                func=ast.Name(id="_mut_cell", ctx=ast.Load()),
                args=[value],
                keywords=[],
            )
        return ast.Assign(targets=[target], value=value)

    def _pattern_mutable_names(self, pat) -> set[str]:
        """Names bound with ``mut`` inside a destructuring pattern."""
        if isinstance(pat, PatIdent):
            return {pat.name} if pat.mutable else set()
        if isinstance(pat, PatTuple):
            names: set[str] = set()
            for elem in pat.elems:
                names |= self._pattern_mutable_names(elem)
            return names
        if isinstance(pat, PatStruct):
            names = set()
            for _, sub in pat.fields:
                names |= self._pattern_mutable_names(sub)
            return names
        if isinstance(pat, PatEnum):
            names = set()
            for arg in pat.args:
                names |= self._pattern_mutable_names(arg)
            return names
        if isinstance(pat, PatOr):
            names = set()
            for alt in pat.alts:
                names |= self._pattern_mutable_names(alt)
            return names
        if isinstance(pat, PatBinding):
            return {pat.name} | self._pattern_mutable_names(pat.inner)
        if isinstance(pat, (PatRef, PatBox)):
            return self._pattern_mutable_names(pat.inner)
        return set()

    def _translate_destructuring_let(self, s: LetStmt) -> list[ast.stmt]:
        """Lower an irrefutable ``let`` destructuring into one binding per name.

        The pattern test of the match machinery is dropped because ``let`` has
        no failing branch: a value of the wrong shape raises at the temporary
        binding instead of selecting an arm.
        """
        if s.value is None:
            raise TranslateError(
                "a destructuring let requires a value",
                s.line,
                s.col,
            )
        self._validate_pattern_bindings(s.pattern)
        temp_name = f"_polyglot_destructure_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        _, bindings = self._pattern_test_bindings(
            s.pattern,
            subject,
            self._option_result_type(s.value),
        )
        statements: list[ast.stmt] = [
            ast.Assign(
                targets=[ast.Name(id=temp_name, ctx=ast.Store())],
                value=self.translate_expr(s.value),
            )
        ]
        mutable_names = self._pattern_mutable_names(s.pattern)
        for name, value in bindings.items():
            statements.append(
                ast.Assign(
                    targets=[ast.Name(id=name, ctx=ast.Store())],
                    value=value,
                )
            )
            if name in mutable_names:
                self._immutable_bindings.discard(name)
            else:
                self._immutable_bindings.add(name)
            self._numeric_types.pop(name, None)
        return statements

    def _translate_let_else(self, s: LetStmt) -> list[ast.stmt]:
        """Lower ``let PAT = value else { diverge };`` to a guarded binding."""
        assert s.else_branch is not None and s.value is not None
        self._validate_pattern_bindings(s.pattern)
        temp_name = f"_polyglot_let_else_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        test, bindings = self._pattern_test_bindings(
            s.pattern,
            subject,
            self._option_result_type(s.value),
        )
        if isinstance(test, ast.Constant) and test.value is True:
            raise TranslateError(
                "let-else requires a refutable pattern",
                s.pattern.line,
                s.pattern.col,
            )
        binding_statements: list[ast.stmt] = [
            ast.Assign(
                targets=[ast.Name(id=name, ctx=ast.Store())],
                value=value,
            )
            for name, value in bindings.items()
        ]
        if isinstance(s.pattern, PatIdent):
            if s.mutable or s.pattern.mutable:
                self._immutable_bindings.discard(s.pattern.name)
            else:
                self._immutable_bindings.add(s.pattern.name)
        else:
            mutable_names = self._pattern_mutable_names(s.pattern)
            for name in bindings:
                if name in mutable_names:
                    self._immutable_bindings.discard(name)
                else:
                    self._immutable_bindings.add(name)
        diverge = self.translate_block_as_body(s.else_branch)
        diverge.append(
            ast.Raise(
                exc=ast.Call(
                    func=ast.Name(id="RuntimeError", ctx=ast.Load()),
                    args=[ast.Constant(value="let-else branch diverged")],
                    keywords=[],
                ),
                cause=None,
            )
        )
        return [
            ast.Assign(
                targets=[ast.Name(id=temp_name, ctx=ast.Store())],
                value=self.translate_expr(s.value),
            ),
            ast.If(test=test, body=binding_statements, orelse=diverge),
        ]

    @staticmethod
    def _assign_flag(name: str, value: bool = True) -> ast.Assign:
        return ast.Assign(
            targets=[ast.Name(id=name, ctx=ast.Store())],
            value=ast.Constant(value=value),
        )

    def _break_statements(
        self,
        kind: str,
        label: str | None,
        line: int,
        col: int,
    ) -> list[ast.stmt]:
        """Lower ``break``/``continue``, propagating labelled outer targets."""
        if not self._loop_contexts:
            raise TranslateError(f"{kind} outside of a loop", line, col)
        index = len(self._loop_contexts) - 1
        if label is not None:
            matches = [
                i
                for i, context in enumerate(self._loop_contexts)
                if context[0] == label
            ]
            if not matches:
                raise TranslateError(f"unknown loop label `{label}`", line, col)
            index = matches[-1]
        depth = (
            self._loop_scope_depths[index]
            if index < len(self._loop_scope_depths)
            else len(self._drop_scopes)
        )
        drops = self._scope_drop_statements(depth, line)
        if index == len(self._loop_contexts) - 1:
            return drops + [ast.Break() if kind == "break" else ast.Continue()]
        flag = self._loop_contexts[index][1 if kind == "break" else 2]
        if flag is None:
            raise TranslateError(f"loop label `{label}` has no control flag", line, col)
        return drops + [self._assign_flag(flag), ast.Break()]

    def _flag_check_statements(self) -> list[ast.stmt]:
        """Emit checks after a loop for control targeting an enclosing loop."""
        checks: list[ast.stmt] = []
        for index in reversed(range(len(self._loop_contexts))):
            _label, break_flag, continue_flag = self._loop_contexts[index]
            for flag, kind in ((break_flag, "break"), (continue_flag, "continue")):
                if flag is None:
                    continue
                if index == len(self._loop_contexts) - 1:
                    body: list[ast.stmt] = [
                        ast.Break() if kind == "break" else ast.Continue()
                    ]
                else:
                    body = [self._assign_flag(flag), ast.Break()]
                checks.append(
                    ast.If(
                        test=ast.Name(id=flag, ctx=ast.Load()),
                        body=body,
                        orelse=[],
                    )
                )
        return checks

    def _translate_loop_statement(
        self, expr: While | WhileLet | For | Loop
    ) -> list[ast.stmt]:
        declarations: list[ast.stmt] = []
        context: tuple[str | None, str | None, str | None] = (
            None,
            None,
            None,
        )
        if expr.label is not None:
            base = f"_polyglot_loop_{self._temp_counter}"
            self._temp_counter += 1
            break_flag = f"{base}_break"
            continue_flag = f"{base}_continue"
            context = (expr.label, break_flag, continue_flag)
            declarations = [
                self._assign_flag(break_flag, False),
                self._assign_flag(continue_flag, False),
            ]
        if isinstance(expr, While):
            node: ast.stmt = self.translate_while(expr, context)
        elif isinstance(expr, WhileLet):
            node = self.translate_while_let(expr, context)
        elif isinstance(expr, For):
            node = self.translate_for(expr, context)
        else:
            node = self.translate_loop(expr, context)
        return [*declarations, node, *self._flag_check_statements()]

    def translate_while(
        self,
        w: While,
        context: tuple[str | None, str | None, str | None] = (None, None, None),
    ) -> ast.While:
        test = self.translate_expr(w.cond)
        self._loop_contexts.append(context)
        self._loop_scope_depths.append(len(self._drop_scopes))
        try:
            body = self.translate_block_as_body(w.body)
        finally:
            self._loop_contexts.pop()
            self._loop_scope_depths.pop()
        return ast.While(test=test, body=body, orelse=[])

    def translate_while_let(
        self,
        w: WhileLet,
        context: tuple[str | None, str | None, str | None] = (None, None, None),
    ) -> ast.While:
        """Lower ``while let pat = value`` with a refutable pattern test."""
        self._validate_pattern_bindings(w.pattern)
        temp_name = f"_polyglot_while_let_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        test, bindings = self._pattern_test_bindings(
            w.pattern,
            subject,
            self._option_result_type(w.value),
        )
        if isinstance(test, ast.Constant) and test.value is True:
            raise TranslateError(
                "while-let requires a refutable pattern",
                w.pattern.line,
                w.pattern.col,
            )
        self._loop_contexts.append(context)
        self._loop_scope_depths.append(len(self._drop_scopes))
        try:
            with self._pattern_scope(list(bindings)):
                body = self.translate_block_as_body(w.body)
        finally:
            self._loop_contexts.pop()
            self._loop_scope_depths.pop()
        for name, value in reversed(list(bindings.items())):
            body.insert(
                0,
                ast.Assign(
                    targets=[ast.Name(id=name, ctx=ast.Store())],
                    value=value,
                ),
            )
        if w.guard is not None:
            # The guard sees the bound names, so it runs after the binding
            # assignments and before the body; a false guard ends the loop.
            body.insert(
                len(bindings),
                ast.If(
                    test=ast.UnaryOp(
                        op=ast.Not(), operand=self.translate_expr(w.guard)
                    ),
                    body=[ast.Break()],
                    orelse=[],
                ),
            )
        loop_body = [
            ast.Assign(
                targets=[ast.Name(id=temp_name, ctx=ast.Store())],
                value=self.translate_expr(w.value),
            ),
            ast.If(
                test=ast.UnaryOp(op=ast.Not(), operand=test),
                body=[ast.Break()],
                orelse=[],
            ),
            *body,
        ]
        loop = ast.While(
            test=ast.Constant(value=True),
            body=loop_body,
            orelse=[],
        )
        return self._loop_with_restores(list(bindings), loop)

    def translate_for(
        self,
        f: For,
        context: tuple[str | None, str | None, str | None] = (None, None, None),
    ) -> ast.For:
        if isinstance(f.pattern, PatIdent):
            target: ast.expr = ast.Name(
                id=f.pattern.name,
                ctx=ast.Store(),
            )
        elif isinstance(f.pattern, PatTuple):
            target = ast.Tuple(
                elts=[self._for_pattern_target(p) for p in f.pattern.elems],
                ctx=ast.Store(),
            )
        else:
            raise TranslateError(
                f"unsupported for pattern {type(f.pattern).__name__}",
                f.line,
                f.col,
            )
        iter_expr = self.translate_expr(f.iter)
        slot_name = self._mutable_map_iter_slot(f.pattern, f.iter)
        slot_was_bound = slot_name is not None and slot_name in self._slot_bindings
        if slot_name is not None:
            self._slot_bindings.add(slot_name)
        self._loop_contexts.append(context)
        self._loop_scope_depths.append(len(self._drop_scopes))
        try:
            if isinstance(f.pattern, PatIdent):
                name = f.pattern.name
                previous_numeric_type = self._numeric_types.get(name)
                previous_binding_type = self._binding_types.get(name)
                loop_type = self._known_expr_type(f.iter)
                self._numeric_types.pop(name, None)
                self._binding_types.pop(name, None)
                if loop_type in _PRIMITIVE_NUMERIC_TYPES:
                    self._numeric_types[name] = loop_type
                    self._binding_types[name] = loop_type
                elif loop_type is not None:
                    self._binding_types[name] = loop_type
                try:
                    with self._pattern_scope([name]):
                        body = self.translate_block_as_body(f.body)
                finally:
                    self._restore_binding(
                        self._numeric_types, name, previous_numeric_type
                    )
                    self._restore_binding(
                        self._binding_types, name, previous_binding_type
                    )
            else:
                body = self.translate_block_as_body(f.body)
        finally:
            self._loop_contexts.pop()
            self._loop_scope_depths.pop()
            if slot_name is not None and not slot_was_bound:
                self._slot_bindings.discard(slot_name)
        loop = ast.For(target=target, iter=iter_expr, body=body, orelse=[])
        return self._loop_with_restores(self._for_pattern_names(f.pattern), loop)

    def _mutable_map_iter_slot(
        self,
        pattern: Pattern,
        iter_expr: Expr,
    ) -> str | None:
        """Return the loop variable that holds a mutable map slot, if any."""
        if not isinstance(iter_expr, MethodCall) or iter_expr.args:
            return None
        if not self._is_hashmap_expr(iter_expr.receiver):
            return None
        if iter_expr.method == "values_mut" and isinstance(pattern, PatIdent):
            return pattern.name
        if (
            iter_expr.method == "iter_mut"
            and isinstance(pattern, PatTuple)
            and len(pattern.elems) == 2
            and isinstance(pattern.elems[1], PatIdent)
        ):
            return pattern.elems[1].name
        return None

    @staticmethod
    def _restore_binding(
        bindings: dict[str, str],
        name: str,
        value: str | None,
    ) -> None:
        if value is None:
            bindings.pop(name, None)
        else:
            bindings[name] = value

    def _for_pattern_target(self, pattern: Pattern) -> ast.expr:
        if isinstance(pattern, PatIdent):
            return ast.Name(id=pattern.name, ctx=ast.Store())
        if isinstance(pattern, PatTuple):
            return ast.Tuple(
                elts=[self._for_pattern_target(p) for p in pattern.elems],
                ctx=ast.Store(),
            )
        raise TranslateError(
            f"unsupported for pattern {type(pattern).__name__}",
            pattern.line,
            pattern.col,
        )

    def translate_loop(
        self,
        lp: Loop,
        context: tuple[str | None, str | None, str | None] = (None, None, None),
    ) -> ast.While:
        self._loop_contexts.append(context)
        self._loop_scope_depths.append(len(self._drop_scopes))
        try:
            body = self.translate_block_as_body(lp.body)
        finally:
            self._loop_contexts.pop()
            self._loop_scope_depths.pop()
        return ast.While(test=ast.Constant(value=True), body=body, orelse=[])

    def translate_if_stmt(self, ifx: IfExpr) -> ast.If:
        test = self.translate_expr(ifx.cond)
        body = self.translate_block_as_body(ifx.then_block)
        orelse: list[ast.stmt] = []
        if isinstance(ifx.else_branch, Block):
            orelse = self.translate_block_as_body(ifx.else_branch)
        elif isinstance(ifx.else_branch, IfExpr):
            orelse = [self.translate_if_stmt(ifx.else_branch)]
        return ast.If(test=test, body=body, orelse=orelse)

    def _translate_iflet_expr(self, ifx: IfLet) -> ast.expr:
        """Lower ``if let pat = value { a } else { b }`` to a Python expression.

        Any refutable pattern supported by ``match`` may be used (including
        ``None``, ``Ok``/``Err`` and wildcard cases). Branch bodies may contain
        simple statements; control-flow statements still require statement
        position because Python cannot put them inside a lambda.
        """
        self._validate_pattern_bindings(ifx.pattern)
        subject_name = f"_polyglot_iflet_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=subject_name, ctx=ast.Load())
        test, bindings = self._pattern_test_bindings(
            ifx.pattern,
            subject,
            self._option_result_type(ifx.value),
        )
        if isinstance(test, ast.Constant) and test.value is True:
            raise TranslateError(
                "if-let expression requires a refutable pattern",
                ifx.pattern.line,
                ifx.pattern.col,
            )
        then_expr = (
            self._translate_block_expr(ifx.then_block)
            if isinstance(ifx.then_block, Block)
            else self.translate_expr(ifx.then_block)
        )
        else_expr = self._translate_else_expr(ifx.else_branch)
        names = sorted(bindings)
        then_call = ast.Call(
            func=ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[ast.arg(arg=name) for name in names],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[],
                ),
                body=then_expr,
            ),
            args=[bindings[name] for name in names],
            keywords=[],
        )
        branch = ast.IfExp(test=test, body=then_call, orelse=else_expr)
        return ast.Call(
            func=ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[ast.arg(arg=subject_name)],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[],
                ),
                body=branch,
            ),
            args=[self.translate_expr(ifx.value)],
            keywords=[],
        )

    def translate_if_let_stmt(self, ifx: IfLet) -> list[ast.stmt]:
        temp_name = f"_polyglot_if_let_{self._temp_counter}"
        self._temp_counter += 1
        temp = ast.Name(id=temp_name, ctx=ast.Load())
        if isinstance(ifx.pattern, PatEnum):
            variant = ifx.pattern.path.split("::")[-1]
            if variant != "Some" or len(ifx.pattern.args) != 1:
                raise TranslateError(
                    "if let currently supports Some(binding)",
                    ifx.pattern.line,
                    ifx.pattern.col,
                )
            binding = ifx.pattern.args[0]
            if not isinstance(binding, PatIdent):
                raise TranslateError(
                    "if let Some pattern requires an identifier binding",
                    binding.line,
                    binding.col,
                )
            test = ast.BoolOp(
                op=ast.And(),
                values=[
                    ast.Call(
                        func=ast.Name(id="isinstance", ctx=ast.Load()),
                        args=[temp, ast.Name(id="_Option", ctx=ast.Load())],
                        keywords=[],
                    ),
                    ast.Call(
                        func=ast.Attribute(
                            value=temp,
                            attr="is_some",
                            ctx=ast.Load(),
                        ),
                        args=[],
                        keywords=[],
                    ),
                ],
            )
            body = [
                ast.Assign(
                    targets=[ast.Name(id=binding.name, ctx=ast.Store())],
                    value=ast.Call(
                        func=ast.Attribute(
                            value=temp,
                            attr="unwrap",
                            ctx=ast.Load(),
                        ),
                        args=[],
                        keywords=[],
                    ),
                )
            ]
            with self._pattern_scope([binding.name]):
                body.extend(self.translate_block_as_body(ifx.then_block))
        else:
            raise TranslateError(
                "if let currently supports Some(binding)",
                ifx.pattern.line,
                ifx.pattern.col,
            )
        if isinstance(ifx.else_branch, Block):
            orelse = self.translate_block_as_body(ifx.else_branch)
        elif isinstance(ifx.else_branch, IfLet):
            orelse = self.translate_if_let_stmt(ifx.else_branch)
        elif isinstance(ifx.else_branch, IfExpr):
            orelse = [self.translate_if_stmt(ifx.else_branch)]
        else:
            orelse = []
        probe = ast.Assign(
            targets=[ast.Name(id=temp_name, ctx=ast.Store())],
            value=self.translate_expr(ifx.value),
        )
        arm = ast.If(test=test, body=body, orelse=orelse)
        return [
            probe,
            *self._shadowed_block_body(self._shadow_slots([binding.name]), [arm]),
        ]

    def translate_match_stmt(
        self,
        m: MatchExpr,
        *,
        target: str | None = None,
        value_position: bool = False,
    ) -> list[ast.stmt]:
        scrutinee_type = self._match_scrutinee_type(m)
        warn_match_issues(
            m,
            scrutinee_type=scrutinee_type,
        )
        temp_name = f"_polyglot_match_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        missing = missing_match_variants(m, scrutinee_type)
        node: ast.stmt | None = (
            ast.Expr(
                value=ast.Call(
                    func=ast.Name(
                        id="_runtime_non_exhaustive_match",
                        ctx=ast.Load(),
                    ),
                    args=[ast.Constant(value=scrutinee_type)],
                    keywords=[],
                ),
            )
            if missing
            else None
        )
        bound: list[str] = []
        for arm in reversed(m.arms):
            self._validate_pattern_bindings(arm.pattern)
            test, bindings = self._pattern_test_bindings(
                arm.pattern,
                subject,
                scrutinee_type,
            )
            bound.extend(bindings)
            with self._pattern_scope(list(bindings)):
                body: list[ast.stmt] = self._translate_match_body(
                    arm.body, target, value_position
                )
            if not body:
                # `1 => { },` is a legal arm; CPython rejects an `if` with no
                # suite, so the empty arm still needs a statement of its own.
                body = [ast.Pass()]
            if arm.guard is not None:
                # The guard reads the names the pattern binds, and the arm's
                # body is where those bindings run: hoisting each one into the
                # test as an assignment expression is what lets the guard see
                # them, and a false guard still falls through to the next arm.
                parts: list[ast.expr] = [] if test is None else [test]
                for name, value in bindings.items():
                    parts.append(
                        ast.BoolOp(
                            op=ast.Or(),
                            values=[
                                ast.NamedExpr(
                                    target=ast.Name(id=name, ctx=ast.Store()),
                                    value=value,
                                ),
                                ast.Constant(value=True),
                            ],
                        )
                    )
                parts.append(self.translate_expr(arm.guard))
                test = (
                    parts[0]
                    if len(parts) == 1
                    else ast.BoolOp(op=ast.And(), values=parts)
                )
            else:
                for name, value in reversed(list(bindings.items())):
                    body.insert(
                        0,
                        ast.Assign(
                            targets=[ast.Name(id=name, ctx=ast.Store())],
                            value=value,
                        ),
                    )
            if test is None:
                node = ast.If(
                    test=ast.Constant(value=True),
                    body=body,
                    orelse=[node] if node is not None else [],
                )
            else:
                node = ast.If(
                    test=test,
                    body=body,
                    orelse=[node] if node is not None else [],
                )
        if node is None:
            node = ast.If(
                test=ast.Constant(value=False),
                body=[ast.Pass()],
                orelse=[],
            )
        probe = ast.Assign(
            targets=[ast.Name(id=temp_name, ctx=ast.Store())],
            value=self.translate_expr(m.scrutinee),
        )
        return [probe, *self._shadowed_block_body(self._shadow_slots(bound), [node])]

    def _pattern_test(
        self,
        pat: Pattern,
        subject: ast.expr,
    ) -> ast.expr | None:
        return self._pattern_test_bindings(pat, subject)[0]

    def _builtin_option_result_pattern(
        self,
        path: str,
        scrutinee_type: str | None,
    ) -> tuple[str, str] | None:
        """Return the built-in Option/Result variant described by ``path``.

        Bare ``Some``/``None``/``Ok``/``Err`` arms are treated as the built-in
        prelude variants unless the scrutinee is statically known to be a
        different enum. User enums can always use a qualified pattern such as
        ``Maybe::Some(x)``.
        """
        parts = path.split("::")
        variant = parts[-1]
        if len(parts) >= 2:
            qualifier = parts[-2]
            if qualifier == "Option" and variant in {"Some", "None"}:
                return "Option", variant
            if qualifier == "Result" and variant in {"Ok", "Err"}:
                return "Result", variant
            return None
        if variant in {"Some", "None"} and scrutinee_type in {None, "Option"}:
            return "Option", variant
        if variant in {"Ok", "Err"} and scrutinee_type in {None, "Result"}:
            return "Result", variant
        return None

    def _option_result_variant_test(
        self,
        container: str,
        variant: str,
        subject: ast.expr,
    ) -> ast.expr:
        method = {
            ("Option", "Some"): "is_some",
            ("Option", "None"): "is_none",
            ("Result", "Ok"): "is_ok",
            ("Result", "Err"): "is_err",
        }[(container, variant)]
        type_name = "_OptionTypes" if container == "Option" else f"_{container}"
        return ast.BoolOp(
            op=ast.And(),
            values=[
                ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[subject, ast.Name(id=type_name, ctx=ast.Load())],
                    keywords=[],
                ),
                ast.Call(
                    func=ast.Attribute(
                        value=subject,
                        attr=method,
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                ),
            ],
        )

    def _pattern_test_bindings(
        self,
        pat: Pattern,
        subject: ast.expr,
        scrutinee_type: str | None = None,
    ) -> tuple[ast.expr, dict[str, ast.expr]]:
        if isinstance(pat, (PatPath, PatEnum)):
            builtin = self._builtin_option_result_pattern(pat.path, scrutinee_type)
            if builtin is not None:
                container, variant = builtin
                args = pat.args if isinstance(pat, PatEnum) else []
                payload_variants = {
                    ("Option", "Some"),
                    ("Result", "Ok"),
                    ("Result", "Err"),
                }
                if (container, variant) in payload_variants:
                    if len(args) != 1:
                        raise TranslateError(
                            f"{variant} pattern requires exactly one payload",
                            pat.line,
                            pat.col,
                        )
                elif args:
                    raise TranslateError(
                        f"{variant} pattern does not take a payload",
                        pat.line,
                        pat.col,
                    )
                test = self._option_result_variant_test(container, variant, subject)
                if not args:
                    return test, {}
                payload = ast.Call(
                    func=ast.Attribute(
                        value=subject,
                        attr="unwrap" if variant != "Err" else "unwrap_err",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                )
                child_test, bindings = self._pattern_test_bindings(
                    args[0],
                    payload,
                )
                if isinstance(child_test, ast.Constant) and child_test.value is True:
                    return test, bindings
                return ast.BoolOp(
                    op=ast.And(),
                    values=[test, child_test],
                ), bindings
        if isinstance(pat, PatWildcard):
            return ast.Constant(value=True), {}
        if isinstance(pat, PatIdent):
            return ast.Constant(value=True), {pat.name: subject}
        if isinstance(pat, PatLiteral):
            return ast.Compare(
                left=subject,
                ops=[ast.Eq()],
                comparators=[self.translate_expr(pat.value)],
            ), {}
        if isinstance(pat, PatRange):
            tests: list[ast.expr] = []
            if pat.start is not None:
                tests.append(
                    ast.Compare(
                        left=subject,
                        ops=[ast.GtE()],
                        comparators=[self.translate_expr(pat.start)],
                    )
                )
            if pat.end is not None:
                tests.append(
                    ast.Compare(
                        left=subject,
                        ops=[ast.LtE() if pat.inclusive else ast.Lt()],
                        comparators=[self.translate_expr(pat.end)],
                    )
                )
            return self._and_pattern_tests(tests), {}
        if isinstance(pat, PatTuple):
            rest_index = next(
                (
                    index
                    for index, elem in enumerate(pat.elems)
                    if isinstance(elem, PatRest)
                    or (
                        isinstance(elem, PatBinding) and isinstance(elem.inner, PatRest)
                    )
                ),
                None,
            )
            has_rest = rest_index is not None
            fixed_count = len(pat.elems) - int(has_rest)
            tests: list[ast.expr] = [
                ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[subject, ast.Name(id="tuple", ctx=ast.Load())],
                    keywords=[],
                ),
                ast.Compare(
                    left=ast.Call(
                        func=ast.Name(id="len", ctx=ast.Load()),
                        args=[subject],
                        keywords=[],
                    ),
                    ops=[ast.Eq() if not has_rest else ast.GtE()],
                    comparators=[ast.Constant(value=fixed_count)],
                ),
            ]
            bindings: dict[str, ast.expr] = {}
            trailing_count = (
                len(pat.elems) - rest_index - 1 if rest_index is not None else 0
            )
            for index, child in enumerate(pat.elems):
                if isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                ):
                    # `(a, ..rest)` binds a tuple of the remaining elements, the
                    # same way `[a, ..rest]` binds a list. Binding the single
                    # element under the rest used to print the second of
                    # `(1, 2, 3)`, which is not the tail.
                    upper = (
                        ast.UnaryOp(
                            op=ast.USub(),
                            operand=ast.Constant(value=trailing_count),
                        )
                        if trailing_count
                        else None
                    )
                    rest_value: ast.expr = ast.Subscript(
                        value=subject,
                        slice=ast.Slice(
                            lower=ast.Constant(value=index),
                            upper=upper,
                            step=None,
                        ),
                        ctx=ast.Load(),
                    )
                    if isinstance(child, PatBinding):
                        bindings[child.name] = rest_value
                    continue
                # Elements after the rest count from the end: `(a, ..mid, d)`
                # must bind the last element, not the one at the rest slot.
                tuple_index = index
                if rest_index is not None and index > rest_index:
                    tuple_index = index - len(pat.elems)
                child_test, child_bindings = self._pattern_test_bindings(
                    child,
                    ast.Subscript(
                        value=subject,
                        slice=ast.Constant(value=tuple_index),
                        ctx=ast.Load(),
                    ),
                )
                tests.append(child_test)
                bindings.update(child_bindings)
            return self._and_pattern_tests(tests), bindings
        if isinstance(pat, PatSlice):
            rest_index = next(
                (
                    index
                    for index, elem in enumerate(pat.elems)
                    if isinstance(elem, PatRest)
                    or (
                        isinstance(elem, PatBinding) and isinstance(elem.inner, PatRest)
                    )
                ),
                None,
            )
            has_rest = rest_index is not None
            fixed_count = len(pat.elems) - int(has_rest)
            tests: list[ast.expr] = [
                ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[
                        subject,
                        ast.Tuple(
                            elts=[
                                ast.Name(id="list", ctx=ast.Load()),
                                ast.Name(id="tuple", ctx=ast.Load()),
                            ],
                            ctx=ast.Load(),
                        ),
                    ],
                    keywords=[],
                ),
                ast.Compare(
                    left=ast.Call(
                        func=ast.Name(id="len", ctx=ast.Load()),
                        args=[subject],
                        keywords=[],
                    ),
                    ops=[ast.GtE() if has_rest else ast.Eq()],
                    comparators=[ast.Constant(value=fixed_count)],
                ),
            ]
            bindings: dict[str, ast.expr] = {}
            trailing_count = (
                len(pat.elems) - rest_index - 1 if rest_index is not None else 0
            )
            for index, child in enumerate(pat.elems):
                is_rest = isinstance(child, PatRest) or (
                    isinstance(child, PatBinding) and isinstance(child.inner, PatRest)
                )
                if is_rest:
                    upper = (
                        ast.UnaryOp(
                            op=ast.USub(),
                            operand=ast.Constant(value=trailing_count),
                        )
                        if trailing_count
                        else None
                    )
                    rest_value = ast.Subscript(
                        value=subject,
                        slice=ast.Slice(
                            lower=ast.Constant(value=rest_index),
                            upper=upper,
                            step=None,
                        ),
                        ctx=ast.Load(),
                    )
                    if isinstance(child, PatBinding):
                        bindings[child.name] = rest_value
                    continue
                sequence_index = index
                if rest_index is not None and index > rest_index:
                    sequence_index = index - len(pat.elems)
                child_test, child_bindings = self._pattern_test_bindings(
                    child,
                    ast.Subscript(
                        value=subject,
                        slice=ast.Constant(value=sequence_index),
                        ctx=ast.Load(),
                    ),
                )
                tests.append(child_test)
                bindings.update(child_bindings)
            return self._and_pattern_tests(tests), bindings
        if isinstance(pat, PatStruct):
            class_name = pat.path.split("::")[-1]
            declared_fields = self.struct_fields.get(class_name)
            if declared_fields is not None:
                used_fields = {name for name, _child in pat.fields}
                extra_fields = used_fields - declared_fields
                if extra_fields:
                    # R1-5: offer the declared field the user most likely meant.
                    from compiler.core.suggest import did_you_mean

                    unknown_fields = sorted(extra_fields)
                    guesses: list[str] = []
                    for field_name in unknown_fields:
                        for guess in did_you_mean(field_name, declared_fields):
                            if guess not in guesses:
                                guesses.append(guess)
                    raise TranslateError(
                        f"struct pattern {pat.path} has unknown fields: "
                        f"{', '.join(unknown_fields)}",
                        pat.line,
                        pat.col,
                        suggestions=guesses,
                        name=unknown_fields[0],
                    )
                missing_fields = declared_fields - used_fields
                if missing_fields and not pat.rest:
                    raise TranslateError(
                        f"struct pattern {pat.path} is missing fields; include '..'",
                        pat.line,
                        pat.col,
                    )
            tests = [
                ast.Call(
                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                    args=[subject, ast.Name(id=class_name, ctx=ast.Load())],
                    keywords=[],
                )
            ]
            bindings = {}
            for name, child in pat.fields:
                child_test, child_bindings = self._pattern_test_bindings(
                    child,
                    ast.Attribute(
                        value=subject,
                        attr=name,
                        ctx=ast.Load(),
                    ),
                )
                tests.append(child_test)
                bindings.update(child_bindings)
            return self._and_pattern_tests(tests), bindings
        if isinstance(pat, PatBinding):
            if isinstance(pat.inner, PatRest):
                return ast.Constant(value=True), {pat.name: subject}
            if not pat.name.isidentifier():
                raise TranslateError(
                    f"invalid binding name {pat.name!r}",
                    pat.line,
                    pat.col,
                )
            test, bindings = self._pattern_test_bindings(pat.inner, subject)
            bindings[pat.name] = subject
            return test, bindings
        if isinstance(pat, PatBox):
            return self._pattern_test_bindings(pat.inner, subject)
        if isinstance(pat, PatConst):
            parts = pat.path.split("::")
            resolved = (
                parts[0] in self.constant_names
                if len(parts) == 1
                else (
                    parts[0] in self.enum_variants
                    and parts[-1] in self.enum_variants[parts[0]]
                )
            )
            if not resolved:
                raise TranslateError(
                    f"unresolved constant pattern {pat.path!r}",
                    pat.line,
                    pat.col,
                )
            return ast.Compare(
                left=subject,
                ops=[ast.Eq()],
                comparators=[self._path_to_expr(pat.path)],
            ), {}
        if isinstance(pat, PatPath):
            return ast.Compare(
                left=subject,
                ops=[ast.Eq()],
                comparators=[self._path_to_expr(pat.path)],
            ), {}
        if isinstance(pat, PatMacro):
            reject_pattern_macro(pat)
        if isinstance(pat, PatRef):
            return self._pattern_test_bindings(pat.inner, subject)
        if isinstance(pat, PatOr):
            alternatives = [
                self._pattern_test_bindings(alt, subject) for alt in pat.alts
            ]
            binding_sets = [frozenset(bindings) for _test, bindings in alternatives]
            if binding_sets and any(
                names != binding_sets[0] for names in binding_sets[1:]
            ):
                raise TranslateError(
                    "or-pattern alternatives must bind the same names",
                    pat.line,
                    pat.col,
                )
            tests = [test for test, _bindings in alternatives]
            names = set().union(*(bindings for _test, bindings in alternatives))
            merged: dict[str, ast.expr] = {}
            for name in names:
                value = alternatives[-1][1][name]
                for test, bindings in reversed(alternatives[:-1]):
                    value = ast.IfExp(
                        test=test,
                        body=bindings[name],
                        orelse=value,
                    )
                merged[name] = value
            return ast.BoolOp(op=ast.Or(), values=tests), merged
        if isinstance(pat, PatEnum):
            enum_name, variant = self._split_path(pat.path)
            comparator: ast.expr
            if enum_name is not None:
                comparator = ast.Attribute(
                    value=ast.Name(id=enum_name, ctx=ast.Load()),
                    attr=self._python_identifier(variant),
                    ctx=ast.Load(),
                )
            else:
                comparator = ast.Name(
                    id=self._python_identifier(variant),
                    ctx=ast.Load(),
                )
            if pat.args:
                tests: list[ast.expr] = [
                    ast.Call(
                        func=ast.Name(id="isinstance", ctx=ast.Load()),
                        args=[subject, ast.Name(id="tuple", ctx=ast.Load())],
                        keywords=[],
                    ),
                    ast.Compare(
                        left=ast.Call(
                            func=ast.Name(id="len", ctx=ast.Load()),
                            args=[subject],
                            keywords=[],
                        ),
                        ops=[ast.Eq()],
                        comparators=[
                            ast.Constant(value=len(pat.args) + 1),
                        ],
                    ),
                    ast.Compare(
                        left=ast.Subscript(
                            value=subject,
                            slice=ast.Constant(value=0),
                            ctx=ast.Load(),
                        ),
                        ops=[ast.Eq()],
                        comparators=[comparator],
                    ),
                ]
                bindings: dict[str, ast.expr] = {}
                for index, child in enumerate(pat.args, start=1):
                    child_test, child_bindings = self._pattern_test_bindings(
                        child,
                        ast.Subscript(
                            value=subject,
                            slice=ast.Constant(value=index),
                            ctx=ast.Load(),
                        ),
                    )
                    tests.append(child_test)
                    bindings.update(child_bindings)
                return self._and_pattern_tests(tests), bindings
            return ast.Compare(
                left=subject,
                ops=[ast.Eq()],
                comparators=[comparator],
            ), {}
        raise TranslateError(
            f"unsupported match pattern {type(pat).__name__}",
            getattr(pat, "line", 0),
            getattr(pat, "col", 0),
        )

    def _validate_pattern_bindings(self, pattern: Pattern) -> set[str]:
        if isinstance(pattern, PatIdent):
            return {pattern.name}
        if isinstance(pattern, PatBinding):
            names = self._validate_pattern_bindings(pattern.inner)
            if pattern.name in names:
                self._duplicate_binding_error(pattern, pattern.name)
            return names | {pattern.name}
        if isinstance(pattern, PatOr):
            alternatives = [
                self._validate_pattern_bindings(alt) for alt in pattern.alts
            ]
            if alternatives and any(
                names != alternatives[0] for names in alternatives[1:]
            ):
                raise TranslateError(
                    "or-pattern alternatives must bind the same names in "
                    f"{self._pattern_text(pattern)}",
                    pattern.line,
                    pattern.col,
                )
            return alternatives[0] if alternatives else set()
        if isinstance(pattern, PatRef | PatBox):
            return self._validate_pattern_bindings(pattern.inner)
        if isinstance(pattern, (PatTuple, PatSlice)):
            children = pattern.elems
        elif isinstance(pattern, PatEnum):
            children = pattern.args
        elif isinstance(pattern, PatStruct):
            children = [child for _name, child in pattern.fields]
        else:
            return set()
        names: set[str] = set()
        for child in children:
            child_names = self._validate_pattern_bindings(child)
            duplicates = names & child_names
            if duplicates:
                self._duplicate_binding_error(
                    pattern,
                    min(duplicates),
                )
            names.update(child_names)
        return names

    def _duplicate_binding_error(self, pattern: Pattern, name: str) -> None:
        raise TranslateError(
            f"duplicate binding {name!r} in pattern {self._pattern_text(pattern)}",
            pattern.line,
            pattern.col,
        )

    def _pattern_text(self, pattern: Pattern) -> str:
        if isinstance(pattern, PatIdent):
            return pattern.name
        if isinstance(pattern, PatWildcard):
            return "_"
        if isinstance(pattern, PatLiteral):
            value = pattern.value
            if hasattr(value, "raw"):
                return value.raw
            return str(getattr(value, "value", value))
        if isinstance(pattern, PatTuple):
            inner = ", ".join(self._pattern_text(item) for item in pattern.elems)
            if len(pattern.elems) == 1:
                inner += ","
            return f"({inner})"
        if isinstance(pattern, PatSlice):
            return f"[{', '.join(self._pattern_text(item) for item in pattern.elems)}]"
        if isinstance(pattern, PatOr):
            return " | ".join(self._pattern_text(item) for item in pattern.alts)
        if isinstance(pattern, PatBinding):
            return f"{pattern.name} @ {self._pattern_text(pattern.inner)}"
        if isinstance(pattern, PatRef):
            return f"&{self._pattern_text(pattern.inner)}"
        if isinstance(pattern, PatRest):
            return ".."
        if isinstance(pattern, PatEnum):
            args = ", ".join(self._pattern_text(item) for item in pattern.args)
            return f"{pattern.path}({args})"
        if isinstance(pattern, PatStruct):
            fields = ", ".join(
                f"{name}: {self._pattern_text(child)}" for name, child in pattern.fields
            )
            return f"{pattern.path} {{ {fields} }}"
        return type(pattern).__name__

    def _and_pattern_tests(self, tests: list[ast.expr]) -> ast.expr:
        if not tests:
            return ast.Constant(value=True)
        if len(tests) == 1:
            return tests[0]
        return ast.BoolOp(op=ast.And(), values=tests)

    def _split_path(self, path: str) -> tuple[str | None, str]:
        parts = path.split("::")
        if len(parts) == 1:
            return None, parts[0]
        return parts[-2], parts[-1]

    def _path_to_expr(self, path: str) -> ast.expr:
        parts = path.split("::")
        expr: ast.expr = ast.Name(
            id=self._python_identifier(parts[0]),
            ctx=ast.Load(),
        )
        for part in parts[1:]:
            expr = ast.Attribute(
                value=expr,
                attr=self._python_identifier(part),
                ctx=ast.Load(),
            )
        return expr

    def _python_identifier(self, name: str) -> str:
        if name in {"None", "True", "False"}:
            return f"{name}_"
        return name

    def _translate_match_body(
        self,
        body: Expr,
        target: str | None = None,
        value_position: bool = False,
    ) -> list[ast.stmt]:
        needs_value = value_position or target is not None
        if isinstance(body, Block):
            if needs_value:
                return self._block_value_stmts(body, target)
            return self._block_statements(body)
        if needs_value:
            return self._value_result_stmts(body, target)
        if isinstance(body, (Break, Continue, Return)):
            # An arm that leaves the block instead of producing a value, as in
            # `None => break`. It is a statement, so it must not go through
            # `translate_expr`, which has no form for control flow.
            return self._control_flow_stmts(body)
        return [ast.Expr(value=self.translate_expr(body))]

    def _control_flow_stmts(self, node: Expr) -> list[ast.stmt]:
        """Lower a `break`/`continue`/`return` written where a value is expected.

        `translate_expr` has no form for control flow, but the statement path
        already handles all three, so the node is re-entered as a statement.
        """
        return self.translate_stmt(ExprStmt(node.line, node.col, node))

    def _block_statements(self, block: Block) -> list[ast.stmt]:
        shadowed = self._block_shadowed_names(block)
        self._visible_names.append(set())
        self._shadow_pending_slots.append({name: slot for name, slot in shadowed})
        try:
            statements: list[ast.stmt] = []
            for stmt in block.stmts:
                statements.extend(self.translate_stmt(stmt))
            if block.tail is not None:
                if isinstance(block.tail, (Break, Continue, Return)):
                    statements.extend(self._control_flow_stmts(block.tail))
                elif isinstance(block.tail, (Loop, While, WhileLet, For)):
                    statements.extend(
                        self.translate_stmt(
                            ExprStmt(block.tail.line, block.tail.col, block.tail)
                        )
                    )
                else:
                    statements.append(ast.Expr(value=self.translate_expr(block.tail)))
        finally:
            self._visible_names.pop()
            self._shadow_pending_slots.pop()
        if shadowed:
            restores = [
                ast.Assign(
                    targets=[ast.Name(id=name, ctx=ast.Store())],
                    value=ast.Name(id=slot, ctx=ast.Load()),
                )
                for name, slot in reversed(shadowed)
            ]
            statements = [
                ast.Try(body=statements, handlers=[], orelse=[], finalbody=restores)
            ]
        return statements

    # ---- block-valued branches --------------------------------------------

    def _value_result_stmts(self, e: Expr, target: str | None) -> list[ast.stmt]:
        """Statements producing `e` either as a return or a binding."""
        if isinstance(e, IfExpr):
            return self._translate_if_tail(e, target)
        if isinstance(e, MatchExpr):
            return self.translate_match_stmt(
                e, target=target, value_position=target is None
            )
        if isinstance(e, (Break, Continue, Return)):
            return self._control_flow_stmts(e)
        if isinstance(e, (Loop, While, WhileLet, For)):
            statements = self.translate_stmt(ExprStmt(e.line, e.col, e))
            if target is None:
                statements.append(ast.Return(value=ast.Constant(value=None)))
            else:
                statements.append(
                    ast.Assign(
                        targets=[ast.Name(id=target, ctx=ast.Store())],
                        value=ast.Constant(value=None),
                    )
                )
            return statements
        value = self.translate_expr(e)
        if target is None:
            return [ast.Return(value=self._coerce_return_value(value))]
        return [
            ast.Assign(
                targets=[ast.Name(id=target, ctx=ast.Store())],
                value=value,
            )
        ]

    def _block_value_stmts(self, block: Block, target: str | None) -> list[ast.stmt]:
        """Run `block` and hand its tail (or unit) to `target`/`return`."""
        shadowed = self._block_shadowed_names(block)
        self._visible_names.append(set())
        self._shadow_pending_slots.append({name: slot for name, slot in shadowed})
        try:
            statements: list[ast.stmt] = []
            for stmt in block.stmts:
                statements.extend(self.translate_stmt(stmt))
            value = (
                self.translate_expr(block.tail)
                if block.tail is not None
                else ast.Constant(value=None)
            )
            if target is None:
                statements.append(ast.Return(value=self._coerce_return_value(value)))
            else:
                statements.append(
                    ast.Assign(
                        targets=[ast.Name(id=target, ctx=ast.Store())],
                        value=value,
                    )
                )
        finally:
            self._visible_names.pop()
            self._shadow_pending_slots.pop()
        if shadowed:
            restores = [
                ast.Assign(
                    targets=[ast.Name(id=name, ctx=ast.Store())],
                    value=ast.Name(id=slot, ctx=ast.Load()),
                )
                for name, slot in reversed(shadowed)
            ]
            statements = [
                ast.Try(body=statements, handlers=[], orelse=[], finalbody=restores)
            ]
        return statements

    def _translate_if_tail(self, e: IfExpr, target: str | None) -> list[ast.stmt]:
        """`if` whose branches are blocks carrying statements."""
        return [
            ast.If(
                test=self.translate_expr(e.cond),
                body=self._block_value_stmts(e.then_block, target),
                orelse=self._if_else_stmts(e.else_branch, target),
            )
        ]

    def _if_else_stmts(self, branch, target: str | None) -> list[ast.stmt]:
        if branch is None:
            value: ast.expr = ast.Constant(value=None)
            if target is None:
                return [ast.Return(value=self._coerce_return_value(value))]
            return [
                ast.Assign(
                    targets=[ast.Name(id=target, ctx=ast.Store())],
                    value=value,
                )
            ]
        if isinstance(branch, Block):
            return self._block_value_stmts(branch, target)
        if isinstance(branch, IfExpr):
            return self._translate_if_tail(branch, target)
        return self._value_result_stmts(branch, target)

    def _block_valued(self, e: Expr) -> bool:
        """True when `e` needs statement lowering to yield its value."""
        if isinstance(e, IfExpr):
            if e.then_block.stmts:
                return True
            branch = e.else_branch
            if isinstance(branch, Block):
                return bool(branch.stmts)
            if isinstance(branch, IfExpr):
                return self._block_valued(branch)
            return False
        if isinstance(e, MatchExpr):
            return any(
                (isinstance(arm.body, Block) and bool(arm.body.stmts))
                or isinstance(arm.body, (Break, Continue, Return))
                for arm in e.arms
            )
        return bool(isinstance(e, (Loop, While, WhileLet, For)))

    def _lower_value_position(self, e: Expr) -> tuple[list[ast.stmt], ast.expr]:
        """Materialise a block-valued `if`/`match` into a temp variable."""
        name = f"_polyglot_value_{self._temp_counter}"
        self._temp_counter += 1
        statements: list[ast.stmt] = [
            ast.Assign(
                targets=[ast.Name(id=name, ctx=ast.Store())],
                value=ast.Constant(value=None),
            )
        ]
        statements.extend(self._value_result_stmts(e, name))
        return statements, ast.Name(id=name, ctx=ast.Load())

    # ---- expressions -------------------------------------------------------

    def translate_opt_expr(self, e: Expr | None) -> ast.expr | None:
        if e is None:
            return None
        return self.translate_expr(e)

    def _coerce_return_value(
        self,
        value: ast.expr | None,
    ) -> ast.expr | None:
        if (
            value is None
            or self._return_numeric_type is None
            or self._return_numeric_type in {"usize", "isize"}
        ):
            return value
        return self._coerce_numeric(value, self._return_numeric_type)

    def infer_type(self, expr: Expr) -> str | None:
        if isinstance(expr, MethodCall):
            receiver_type = self._known_expr_type(expr.receiver)
            if expr.method == "len":
                if receiver_type in {"Vec", "String", "HashMap", "BTreeMap", "HashSet"}:
                    return "usize"
                return self._method_return_types.get(
                    (receiver_type, expr.method),
                )
            # M3: nested collection method return types
            if receiver_type and receiver_type.split(":", 1)[0] in {
                "HashMap",
                "BTreeMap",
            }:
                if expr.method == "get":
                    return self._nested_get_value_type(expr.receiver)
                if expr.method == "get_mut":
                    return self._nested_get_value_type(expr.receiver)
                if expr.method in {"keys", "values", "iter"}:
                    return "Vec"
            if receiver_type == "Option" and expr.method == "unwrap":
                return self._option_unwrap_type(expr.receiver)
            return self._method_return_types.get(
                (receiver_type, expr.method),
            )
        if isinstance(expr, Cast) and isinstance(expr.ty, TypeName):
            return expr.ty.name
        if isinstance(expr, Range):
            return (
                self._known_expr_type(expr.end) if expr.end is not None else None
            ) or (self._known_expr_type(expr.start) if expr.start is not None else None)
        if isinstance(expr, Binary):
            left_type = self._known_expr_type(expr.left)
            right_type = self._known_expr_type(expr.right)
            if expr.op in {"&&", "||"}:
                # Logical operators combine two `bool` operands; their
                # operands' own types must not leak into the result type.
                return "bool"
            if left_type is not None and right_type is not None:
                self._check_type_boundary(
                    right_type,
                    left_type,
                    expr.line,
                    expr.col,
                    getattr(expr, "span", None),
                )
            if expr.op in {"==", "!=", "<", ">", "<=", ">="}:
                return "bool"
            return left_type or right_type
        return None

    def _nested_get_value_type(self, receiver: Expr) -> str | None:
        """Return the language type of the value stored in a map receiver."""
        if isinstance(receiver, Ident):
            binding = self._binding_types.get(receiver.name)
            if binding and ":" in binding:
                value_kind = binding.split(":", 1)[1]
                if value_kind in {"HashMap", "BTreeMap", "HashSet", "Vec"}:
                    return value_kind
            return None
        if isinstance(receiver, Paren):
            return self._nested_get_value_type(receiver.inner)
        return None

    def _option_unwrap_type(self, receiver: Expr) -> str | None:
        """Return the payload type of Option::unwrap from a get chain."""
        if isinstance(receiver, MethodCall):
            if receiver.method in {"get", "get_mut"}:
                return self._nested_get_value_type(receiver.receiver)
            if receiver.method == "unwrap":
                return self._option_unwrap_type(receiver.receiver)
        if isinstance(receiver, Paren):
            return self._option_unwrap_type(receiver.inner)
        return None

    def _known_expr_type(self, expr: Expr) -> str | None:
        inferred = self.infer_type(expr)
        if inferred is not None:
            return inferred
        if isinstance(expr, Ident):
            return self._numeric_types.get(
                expr.name,
                self._binding_types.get(expr.name),
            )
        if isinstance(expr, StructLiteral):
            return expr.path.split("::")[-1]
        if isinstance(expr, Field):
            receiver_type = self._known_expr_type(expr.receiver)
            return self.struct_field_types.get(receiver_type or "", {}).get(
                expr.name,
            )
        if isinstance(expr, Paren):
            return self._known_expr_type(expr.inner)
        if isinstance(expr, Unary) and expr.op == "*":
            # `*w` names the `Deref` target, so a receiver this lane rewrote
            # still answers with the type whose methods it will reach.
            return self._deref_target_type(self._known_expr_type(expr.operand))
        return literal_type_name(expr)

    def _option_value_type_name(self, ty: Type | None) -> str | None:
        """The payload type name of an `Option<T>` annotation, or None.

        The binding table records only `"Option"`, so a chain that asks what
        `s?.x` steps through needs this second name. A payload that is itself a
        collection (`Option<Vec<i64>>`) or a scalar (`Option<i64>`) answers a
        name this check then finds no struct for, and the field step is left
        alone — the map is a hint, never a refusal by itself.
        """
        if not isinstance(ty, TypeName):
            return None
        resolved = self._resolve_alias_type(ty)
        if isinstance(resolved, TypeName):
            ty = resolved
        if ty.name != "Option" or not ty.args:
            return None
        payload = ty.args[0]
        if isinstance(payload, TypeRef):
            payload = payload.inner
        if isinstance(payload, TypeName):
            return payload.name
        return None

    def _call_declared_type(self, subject: Expr) -> Type | None:
        """The declared answer of a call, free function or method alike.

        Three shapes answer: a free function (`make()`), an associated function
        (`Point::make()`), and a method call whose receiver type the front end
        already knows (`s.make()`). Everything else — a function held in a
        binding, a method on a receiver of unknown type, an `impl` this program
        does not declare — answers None and leaves the chain alone.
        """
        name = self._call_fn_name(subject)
        if name is not None:
            return self._function_return_nodes.get(name)
        if isinstance(subject, MethodCall):
            target = self._expr_struct_type(subject.receiver)
            if target is None:
                return None
            return self._method_return_nodes.get((target, subject.method))
        if isinstance(subject, Call) and isinstance(subject.func, Path):
            segments = list(subject.func.segments)
            if len(segments) < 2:
                return None
            target = segments[-2]
            if target == "Self":
                target = self._current_impl_type
            if target is None:
                return None
            return self._method_return_nodes.get((target, segments[-1]))
        return None

    def _call_declared_name(self, subject: Expr) -> str | None:
        """The declared answer of a free-function call, when it is a plain name.

        A call used as the subject of `?.` answers whatever its `fn` declares,
        so `make()?.x` must not be typed from thin air just because the value
        is not a local. Only an `Option<T>` payload and a plain struct name are
        read here; a collection, a scalar, an `impl` method (`Self::make()`) or
        a function this program does not declare all answer None and leave the
        chain unchecked, exactly as an unresolved binding does.
        """
        declared = self._call_declared_type(subject)
        if not isinstance(declared, TypeName):
            return None
        resolved = self._resolve_alias_type(declared)
        if isinstance(resolved, TypeName):
            return resolved.name
        return None

    def _call_fn_name(self, subject: Expr) -> str | None:
        """The single-segment name a call expression resolves to."""
        if not isinstance(subject, Call):
            return None
        if isinstance(subject.func, Ident):
            return subject.func.name
        if isinstance(subject.func, Path) and len(subject.func.segments) == 1:
            return subject.func.segments[0]
        return None

    def _call_option_payload(self, subject: Expr) -> str | None:
        """The `T` in a `fn ... -> Option<T>`, when the call names one."""
        return self._option_value_type_name(self._call_declared_type(subject))

    def _chain_subject_struct(self, subject: Expr) -> str | None:
        """The struct a `?.` chain runs on, when the annotation names one."""
        while isinstance(subject, Paren):
            subject = subject.inner
        binding = None
        if isinstance(subject, Ident):
            binding = self._option_value_types.get(subject.name)
        if binding is not None:
            return binding
        payload = self._call_option_payload(subject)
        if payload is not None:
            return payload
        declared = self._call_declared_name(subject)
        if declared is not None and declared != "Option":
            return declared
        type_name = self._known_expr_type(subject)
        if type_name is None:
            return None
        if type_name.startswith("Option<") and type_name.endswith(">"):
            return type_name[len("Option<") : -1]
        if type_name == "Option":
            return None
        return type_name

    def _check_field_exists(
        self,
        struct_type: str | None,
        field_name: str,
        node: Expr,
    ) -> None:
        """Refuse a field no struct declares, at the position of the access.

        Only a type this program declares statically can be refused: a name
        that is not in `struct_fields` is either a host type, a collection or a
        value whose type the front end never learned, and guessing there would
        refuse working code. A union's members are reached through its variants,
        not through `struct_fields` alone, so unions are left alone too.
        """
        if struct_type is None:
            return
        declared = self.struct_fields.get(struct_type)
        if declared is None or field_name in declared:
            return
        if struct_type in self.union_names or struct_type in self.enum_names:
            return
        from compiler.core.suggest import did_you_mean

        raise TranslateError(
            f"`{struct_type}` has no field `{field_name}`",
            node.line,
            node.col,
            getattr(node, "span", None),
            suggestions=did_you_mean(field_name, declared),
            name=field_name,
        )

    def _check_method_exists(self, node: MethodCall) -> None:
        """Refuse a near-miss method on a container or string typed value.

        `xs.lengh()` compiled and then failed at run time with
        `'list' object has no attribute 'lengh'`: a typo the front end can see,
        because it already knows `xs` is a `Vec`. Only a name close to one the
        language really lowers is refused — `_METHOD_HANDLER_NAMES` plus the
        rewrites above are the vocabulary, so a far-off name stays a host
        attribute error rather than a guess about a surface this backend does
        not own.
        """
        from compiler.core.suggest import did_you_mean

        receiver_type = self._known_expr_type(node.receiver)
        if receiver_type is None and self._is_vec_expr(node.receiver):
            receiver_type = "Vec"
        if receiver_type is None:
            # A literal carries its type on the node; `let s = "hi"` keeps it
            # in `_string_bindings`, since the binding table has no entry.
            receiver_type = literal_type_name(node.receiver)
        if (
            receiver_type is None
            and isinstance(node.receiver, Ident)
            and node.receiver.name in self._string_bindings
        ):
            receiver_type = "String"
        if receiver_type is None:
            return
        # A user struct's methods live in its `impl` blocks. A near miss
        # (`p.norn()` for `p.norm()`) used to reach CPython and die with a
        # bare AttributeError; R1-5's hint vocabulary now covers declared
        # methods too, without guessing at host objects.
        declared_methods = {
            method.name
            for impl in self.impl_blocks.get(receiver_type, ())
            for method in impl.items
            if isinstance(method, FnDecl)
        }
        if declared_methods:
            if node.method in declared_methods:
                return
            guesses = did_you_mean(node.method, declared_methods)
            if guesses:
                raise TranslateError(
                    f"`{receiver_type}` has no method `{node.method}`",
                    node.line,
                    node.col,
                    getattr(node, "span", None),
                    suggestions=guesses,
                    name=node.method,
                )
        if receiver_type not in _CONTAINER_TYPES:
            return
        vocabulary = set(Translator._METHOD_HANDLER_NAMES) | _METHOD_REWRITES
        vocabulary |= set(_OPTION_MEMBERS)
        host_type = _HOST_TYPES.get(receiver_type)
        if receiver_type == "VecDeque":
            # A deque lowers to the runtime `_VecDeque`, not to `collections.deque`.
            host_type = _VecDeque
        if host_type is not None:
            vocabulary |= {name for name in dir(host_type) if not name.startswith("_")}
        if node.method in vocabulary:
            return
        guesses = did_you_mean(node.method, vocabulary)
        if not guesses:
            return
        raise TranslateError(
            f"`{receiver_type}` has no method `{node.method}`",
            node.line,
            node.col,
            getattr(node, "span", None),
            suggestions=guesses,
            name=node.method,
        )

    def _check_chain_subject(self, chain: OptChain) -> None:
        """`?.` steps through an `Option`; a plain subject is E014."""
        subject = chain.base
        while isinstance(subject, Paren):
            subject = subject.inner
        if isinstance(subject, (OptionSome, OptionNone)):
            return
        type_name = self._call_declared_name(subject)
        if type_name is None:
            type_name = self._known_expr_type(subject)
        if type_name is None:
            # A string literal carries its type on the node, and a binding made
            # from one lives in `_string_bindings`: the binding table has no
            # entry for either. Without these two the subject looked untyped
            # and `s?.len()` on a `String` walked through as an `Option`.
            type_name = literal_type_name(subject)
        if (
            type_name is None
            and isinstance(subject, Ident)
            and subject.name in self._string_bindings
        ):
            type_name = "String"
        if type_name is None:
            return
        if type_name == "Option" or type_name.startswith("Option<"):
            return
        from backends.errors import OptionalChainSubjectError

        raise OptionalChainSubjectError(
            f"`?.` needs an `Option`, but `{type_name}` is not one",
            chain.line,
            chain.col,
            getattr(chain, "span", None),
        )

    def _chain_result_label(self, receiver: Expr) -> str | None:
        """Name the `Option` a `.` is about to reach, or None when it is not one."""
        inner = receiver
        while isinstance(inner, Paren):
            inner = inner.inner
        if isinstance(inner, OptChain):
            return "the chain"
        if self._known_expr_type(inner) == "Option":
            return "this `Option`"
        return None

    def _check_chain_result_member(self, receiver: Expr, name: str, node: Expr) -> None:
        """Refuse a member the wrapper does not carry after a `?.` result.

        `a?.b` answers an `Option`, so `a?.b.len()` asks the wrapper for `len`
        and used to fail at run time with `object of type '_Option' has no
        len()`. The wrapper's own API (`is_some`, `unwrap`, ...) keeps working;
        anything else is E003 with the two ways out named in the message.
        """
        label = self._chain_result_label(receiver)
        if label is None:
            return
        if (
            name in _OPTION_MEMBERS
            or name in _OPTION_PASSTHROUGH_METHODS
            or name in _OPTION_HELPER_METHODS
        ):
            return
        wanted = f"?.{name}" + ("()" if isinstance(node, MethodCall) else "")
        from compiler.core.suggest import did_you_mean

        if label == "the chain":
            detail = (
                f"the chain answers an `Option`, so write `{wanted}` as a further "
                f"hop or call `.unwrap()` first"
            )
        else:
            detail = (
                f"this value is an `Option`, so call `.unwrap()` first or write "
                f"`{wanted}` to step through it"
            )
        raise TranslateError(
            f"`{name}` is not a member of `Option`: {detail}",
            node.line,
            node.col,
            getattr(node, "span", None),
            suggestions=list(did_you_mean(name, _OPTION_MEMBERS)),
            name=name,
        )

    def _check_chain_fields(self, chain: OptChain) -> None:
        """Walk a chain's field steps until a step's type stops being known."""
        current = self._chain_subject_struct(chain.base)
        for kind, key in chain.steps:
            if current is None:
                return
            if kind != "field":
                # A call or index step answers a type this front end does not
                # track; the remaining steps stay unchecked rather than guessed.
                return
            self._check_field_exists(current, str(key), chain)
            current = self.struct_field_types.get(current, {}).get(str(key))

    def _fold_const_call(self, e: Call) -> ast.expr | None:
        """Fold a call to a `const fn` whose arguments are all literals.

        A folder that cannot read the body returns ``None`` and the ordinary
        call is emitted, so a body using something outside the folder's reach
        still runs correctly — it just runs at run time instead of folding.
        """
        name = e.func.name
        decl = self._const_fn_bodies.get(name)
        if decl is None or decl.body is None or len(e.args) != len(decl.params):
            return None
        values: list[object] = []
        for arg in e.args:
            node = self.translate_expr(arg)
            if not isinstance(node, ast.Constant):
                return None
            values.append(node.value)
        env: dict[str, object] = {}
        for param, value in zip(decl.params, values):
            pattern = param.pattern
            if not isinstance(pattern, PatIdent):
                return None
            env[pattern.name] = value
        if self._const_fold_depth > 32:
            return None
        self._const_fold_depth += 1
        try:
            folded = self._eval_const_block(decl.body, env)
        except _ConstEvalUnsupported:
            return None
        finally:
            self._const_fold_depth -= 1
        if isinstance(folded, (bool, int, float, str)) or folded is None:
            return ast.Constant(value=folded)
        return None

    def _eval_const_block(self, block: Block, env: dict[str, object]) -> object:
        for stmt in block.stmts:
            if (
                not isinstance(stmt, LetStmt)
                or not isinstance(stmt.pattern, PatIdent)
                or stmt.value is None
            ):
                raise _ConstEvalUnsupported("a statement that is not `let x = ...`")
            env[stmt.pattern.name] = _eval_const_node(
                self.translate_expr(stmt.value), env, self._fold_const_values
            )
        if block.tail is None:
            raise _ConstEvalUnsupported("a body with no tail expression")
        return _eval_const_node(
            self.translate_expr(block.tail), env, self._fold_const_values
        )

    def _fold_const_values(self, name: str, values: list[object]) -> object:
        """Evaluate a nested `const fn` call inside a const body."""
        decl = self._const_fn_bodies.get(name)
        if decl is None or decl.body is None or len(decl.params) != len(values):
            raise _ConstEvalUnsupported("a call to a function that does not fold")
        if self._const_fold_depth > 32:
            raise _ConstEvalUnsupported("a const call nested too deep")
        env: dict[str, object] = {}
        for param, value in zip(decl.params, values):
            if not isinstance(param.pattern, PatIdent):
                raise _ConstEvalUnsupported("a parameter that is not a name")
            env[param.pattern.name] = value
        self._const_fold_depth += 1
        try:
            return self._eval_const_block(decl.body, env)
        finally:
            self._const_fold_depth -= 1

    def _order_call_arguments(self, call: Call, name: str) -> list[Expr]:
        """Put a call's arguments in parameter order, filling defaults.

        Named arguments and omitted trailing defaults are a front-end
        convenience: every backend receives the same positional call, so an
        extension method or a chain step cannot see a second calling
        convention.
        """
        names = self._function_param_names.get(name)
        if names is None:
            if any(call.arg_names):
                raise TranslateError(
                    f"`{name}` does not accept named arguments",
                    call.line,
                    call.col,
                    getattr(call, "span", None),
                )
            return call.args
        got: dict[str, Expr] = {}
        positional: list[Expr] = []
        for index, argument in enumerate(call.args):
            label = call.arg_names[index] if index < len(call.arg_names) else None
            if label is None:
                positional.append(argument)
                continue
            if label not in names:
                from compiler.core.suggest import did_you_mean

                raise TranslateError(
                    f"`{name}` has no parameter `{label}`",
                    argument.line,
                    argument.col,
                    getattr(argument, "span", None),
                    suggestions=did_you_mean(label, names),
                    name=label,
                )
            if label in got:
                raise TranslateError(
                    f"`{name}` got parameter `{label}` more than once",
                    argument.line,
                    argument.col,
                    getattr(argument, "span", None),
                )
            got[label] = argument
        if len(positional) > len(names):
            expected = len(names)
            plural = "" if expected == 1 else "s"
            raise TranslateError(
                f"{name} expects {expected} argument{plural}, got {len(positional)}",
                call.line,
                call.col,
                getattr(call, "span", None),
            )
        ordered: list[Expr] = []
        defaults = self._function_defaults.get(name, [])
        for index, parameter in enumerate(names):
            if index < len(positional):
                if parameter in got:
                    raise TranslateError(
                        f"`{parameter}` is both positional and named",
                        call.line,
                        call.col,
                        getattr(call, "span", None),
                    )
                ordered.append(positional[index])
            elif parameter in got:
                ordered.append(got[parameter])
            elif index < len(defaults) and defaults[index] is not None:
                ordered.append(defaults[index])
            else:
                raise TranslateError(
                    f"`{name}` is missing argument `{parameter}`",
                    call.line,
                    call.col,
                    getattr(call, "span", None),
                )
        return ordered

    def _check_call_arguments(self, call: Call) -> None:
        if isinstance(call.func, Ident):
            name = call.func.name
        elif isinstance(call.func, Path):
            name = call.func.segments[-1]
        else:
            return
        check_host_call_arity(
            name,
            call.args,
            line=call.line,
            col=call.col,
            span=call.span,
        )
        parameter_types = self._function_signatures.get(name)
        if parameter_types is None:
            return
        arguments = self._order_call_arguments(call, name)
        # A call with the wrong number of arguments has no safe lowering; the
        # host seam's arity table only covers reserved names, so a user `fn`
        # would otherwise reach Python with `takes N positional arguments`.
        if len(arguments) != len(parameter_types):
            expected = len(parameter_types)
            plural = "" if expected == 1 else "s"
            raise TranslateError(
                f"{name} expects {expected} argument{plural}, got {len(arguments)}",
                call.line,
                call.col,
                getattr(call, "span", None),
            )
        for argument, expected_type in zip(arguments, parameter_types):
            self._check_type_boundary(
                self._known_expr_type(argument),
                expected_type,
                argument.line,
                argument.col,
                getattr(argument, "span", None),
            )

    def _is_integer_type_name(self, ty: str | None) -> bool:
        if ty is None:
            return False
        return ty in _INT_TYPE_BITS or ty in {"isize", "usize"}

    def _check_type_boundary(
        self,
        source_type: str | None,
        expected_type: str | None,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        if source_type is None or expected_type is None:
            return
        # M4: implicit conversion between different integer types requires `as`
        if self._is_integer_type_name(source_type) and self._is_integer_type_name(
            expected_type
        ):
            if source_type != expected_type:
                raise TypeErrorForBoundary(
                    source_type,
                    expected_type,
                    line,
                    col,
                    span,
                )
            return
        # fallback for pointer-sized cases
        source_ty = TypeName(line, col, source_type)
        expected_ty = TypeName(line, col, expected_type)
        source_is_pointer_sized = is_usize_type(source_ty) or is_isize_type(source_ty)
        expected_is_pointer_sized = is_usize_type(expected_ty) or is_isize_type(
            expected_ty
        )
        if (
            (source_is_pointer_sized and is_i64_type(expected_ty))
            or (expected_is_pointer_sized and is_i64_type(source_ty))
            or (
                source_is_pointer_sized
                and expected_is_pointer_sized
                and source_type != expected_type
            )
        ):
            raise TypeErrorForBoundary(
                source_type,
                expected_type,
                line,
                col,
                span,
            )
        if scalar_family_mismatch(source_type, expected_type):
            raise LiteralTypeError(source_type, expected_type, line, col, span)

    def _check_usize_method_args(self, expr: MethodCall) -> None:
        if expr.method in {"repeat", "is_char_boundary"}:
            indexes = (0,)
        elif self._is_vec_expr(expr.receiver):
            indexes = {
                "get": (0,),
                "truncate": (0,),
                "rotate_left": (0,),
                "rotate_right": (0,),
                "swap": (0, 1),
                "resize": (0,),
                "split_off": (0,),
                "windows": (0,),
                "chunks": (0,),
                "insert": (0,),
                "remove": (0,),
            }.get(expr.method, ())
        else:
            indexes = ()
        for index in indexes:
            if index < len(expr.args):
                arg = expr.args[index]
                self._check_type_boundary(
                    self._known_expr_type(arg),
                    "usize",
                    arg.line,
                    arg.col,
                    getattr(arg, "span", None),
                )

    def _is_vec_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Ident):
            return self._binding_types.get(expr.name) == "Vec"
        if isinstance(expr, (ArrayExpr, RepeatArray)):
            return True
        if isinstance(expr, MacroCall) and expr.path == "vec":
            return True
        if isinstance(expr, MethodCall):
            return self._is_vec_expr(expr.receiver)
        if isinstance(expr, Unary) and expr.op == "*":
            # A receiver this lane wrote itself to spell a `Deref` step: the
            # value behind it is whatever the target names.
            target = self._deref_target_type(self._known_expr_type(expr.operand))
            return target == "Vec"
        if isinstance(expr, Field):
            return self._expr_struct_type(expr) == "Vec"
        if isinstance(expr, Paren):
            return self._is_vec_expr(expr.inner)
        return False

    def _is_string_expr(self, expr: Expr) -> bool:
        if isinstance(expr, LitStr):
            return True
        if isinstance(expr, Ident):
            return self._binding_types.get(expr.name) == "String"
        if isinstance(expr, MethodCall) and expr.method in {
            "insert_str",
            "replace",
            "replacen",
            "retain",
            "split_off",
            "to_ascii_lowercase",
            "to_ascii_uppercase",
            "to_lowercase",
            "to_string",
            "to_uppercase",
            "trim",
            "trim_end",
            "trim_end_matches",
            "trim_matches",
            "trim_start",
            "trim_start_matches",
        }:
            return True
        if isinstance(expr, MacroCall) and expr.path == "format":
            return True
        if isinstance(expr, Field):
            receiver_type = self._known_expr_type(expr.receiver)
            return (
                self.struct_field_types.get(receiver_type or "", {}).get(
                    expr.name,
                )
                == "String"
            )
        if isinstance(expr, Paren):
            return self._is_string_expr(expr.inner)
        return False

    def _is_extend_impl(self, impl: ImplBlock) -> bool:
        """True when the block carries `#[extend]`."""
        return any(getattr(attr, "name", "") == "extend" for attr in impl.attributes)

    def _extend_helper_name(self, target: str, method: str) -> str:
        """The module-level name an `#[extend]` method lowers to."""
        safe = target.replace("<", "_").replace(">", "").replace(",", "_")
        return f"_extend_{safe}_{method}".replace(" ", "")

    def _extend_helper_for(self, e: MethodCall) -> str | None:
        """The helper for this call, when the receiver names an extended type.

        An unannotated `let s = "hello";` gives the translator no type name,
        and refusing the call there would put `&extend` back where it started. So
        an unresolved receiver falls back to the one extension that owns the
        method name: with a single candidate the call can only mean that one,
        and with two the ordinary path stays in charge rather than guessing.
        """
        if not self._extend_helpers:
            return None
        receiver_type = self._expr_struct_type(e.receiver)
        if receiver_type is None:
            receiver_type = self._known_expr_type(e.receiver)
        if receiver_type is not None:
            helper = self._extend_helpers.get((receiver_type, e.method))
            if helper is not None:
                return helper
        candidates = [
            name
            for (target, method), name in self._extend_helpers.items()
            if method == e.method
        ]
        return candidates[0] if len(candidates) == 1 else None

    def _deref_target_type(self, type_name: str | None) -> str | None:
        """The `Target` a program writes in `impl Deref for T`.

        `Deref` is the one trait the lane reads structurally rather than for
        its methods: it says `T` stands in for another type, and method lookup
        walks through it. The target is read from the associated `type Target`
        so a method call can be resolved on the far side of the step.
        """
        if type_name is None:
            return None
        for impl in self.impl_blocks.get(type_name, ()):
            if not isinstance(impl.trait, TypeName) or impl.trait.name != "Deref":
                continue
            for item in impl.items:
                if isinstance(item, TypeAlias) and item.name == "Target":
                    return self._binding_type_name(item.ty)
            return None
        return None

    def _autoderef_chain(self, receiver: Expr, method: str | None = None) -> Expr:
        """Wrap `receiver` in the `*` steps lookup would take, up to four.

        Each step is written as `*receiver` so the rest of the translation
        sees the type autoderef arrives at. `method` is the name being looked
        up: a name the receiver type declares stops the walk, because a
        method on the type itself outranks one behind a `Deref`.
        """
        type_name = self._known_expr_type(receiver)
        for _ in range(4):
            if type_name is None:
                break
            if method is not None and (type_name, method) in self._method_return_types:
                break
            target = self._deref_target_type(type_name)
            if target is None or target == type_name:
                break
            receiver = Unary(
                line=receiver.line,
                col=receiver.col,
                span=None,
                op="*",
                operand=receiver,
            )
            type_name = target
        return receiver

    def _autoderef_receiver(self, e: MethodCall) -> MethodCall:
        """Spell out the `Deref` steps method lookup would take.

        `w.push(4)` on a `Wrapper` that derefs to `Vec<i64>` names a method the
        wrapper does not declare. Rust finds it one step down; without this
        rewrite the call reaches the host as `dataclass.push` and dies with an
        `AttributeError` that reads like a typo in the source.
        """
        receiver = self._autoderef_chain(e.receiver, method=e.method)
        if receiver is e.receiver:
            return e
        return dataclasses.replace(e, receiver=receiver)

    def _is_user_method_call(self, e: MethodCall) -> bool:
        """True when ``e`` resolves to a method declared in an ``impl`` block."""
        receiver_type = self._expr_struct_type(e.receiver)
        if receiver_type is None:
            receiver_type = self._known_expr_type(e.receiver)
        return (
            receiver_type is not None
            and (receiver_type, e.method) in self._method_return_types
        )

    def _unwrap_paren(self, expr: Expr) -> Expr:
        while isinstance(expr, Paren):
            expr = expr.inner
        return expr

    def _integer_literal_value(self, expr: Expr) -> int | None:
        expr = self._unwrap_paren(expr)
        if isinstance(expr, LitInt):
            return int(expr.value)
        if isinstance(expr, Unary) and expr.op == "-":
            inner = self._integer_literal_value(expr.operand)
            return -inner if inner is not None else None
        return None

    def _int_range(self, ty: str) -> tuple[int, int] | None:
        if ty in {"isize", "usize"}:
            w = self.target_width
            if ty == "usize":
                return (0, (1 << w) - 1)
            return (-(1 << (w - 1)), (1 << (w - 1)) - 1)
        if ty not in _INT_TYPE_BITS:
            return None
        bits, signed = _INT_TYPE_BITS[ty]
        if signed:
            return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
        return (0, (1 << bits) - 1)

    def _unit_of_expr(self, expr) -> str | None:
        """The unit a value expression is written in, when it is visible here."""
        if isinstance(expr, (LitInt, LitFloat)):
            return expr.unit
        if isinstance(expr, Ident):
            return self._binding_units.get(expr.name)
        if isinstance(expr, Paren):
            return self._unit_of_expr(expr.inner)
        if isinstance(expr, Cast) and isinstance(expr.ty, TypeName):
            return expr.ty.unit
        return None

    def translate_cast(self, node: Cast) -> ast.expr:
        inner = self.translate_expr(node.expr)
        if isinstance(node.ty, TypeName):
            target = node.ty.name
            target_unit = node.ty.unit
            source_unit = self._unit_of_expr(node.expr)
            if target in {"f32", "f64"} and target_unit and source_unit:
                from compiler.units import unit_signature

                source_sig = unit_signature(
                    source_unit, self._unit_table, node.line, node.col
                )
                target_sig = unit_signature(
                    target_unit, self._unit_table, node.line, node.col
                )
                if source_sig is not None and target_sig is not None:
                    factor = source_sig[1] / target_sig[1]
                    if factor != 1.0:
                        inner = ast.BinOp(
                            left=inner,
                            op=ast.Mult(),
                            right=ast.Constant(value=factor),
                        )
            # Pointer-sized casts keep existing helpers (range-checked)
            if target in {"isize", "usize"}:
                helper = "_cast_isize" if target == "isize" else "_cast_usize"
                return ast.Call(
                    func=ast.Name(id=helper, ctx=ast.Load()),
                    args=[inner],
                    keywords=[],
                )
            # All fixed-width integer casts
            if target in _INT_TYPE_BITS:
                lit = self._integer_literal_value(node.expr)
                literal_oob = False
                if lit is not None:
                    rng = self._int_range(target)
                    if rng is not None and not (rng[0] <= lit <= rng[1]):
                        literal_oob = True
                helper = f"_cast_{target}"
                call = ast.Call(
                    func=ast.Name(id=helper, ctx=ast.Load()),
                    args=[inner],
                    keywords=[],
                )
                if literal_oob:
                    call.keywords.append(
                        ast.keyword(
                            arg="literal_out_of_range", value=ast.Constant(value=True)
                        )
                    )
                return call
            return self._coerce_numeric(inner, target)
        return inner

    _METHOD_HANDLER_NAMES: ClassVar[dict[str, tuple[str, ...]]] = {
        "all": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "and": (
            "_handle_collection_methods",
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "any": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "as_bytes": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "as_slice": ("_handle_tail_methods",),
        "binary_search": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "binary_search_by": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "binary_search_by_key": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "bytes": ("_handle_tail_methods",),
        "chain": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "char_indices": ("_handle_tail_methods",),
        "chars": ("_handle_tail_methods",),
        "chunks": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "chunks_exact": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "clone": ("_handle_tail_methods",),
        "concat": (
            "_handle_polymorphic_methods",
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "contains": (
            "_handle_collection_methods",
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "contains_key": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "dedup": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "drop_while": ("_handle_vec_iterator_methods",),
        "each_cons": ("_handle_vec_iterator_methods",),
        "each_slice": ("_handle_vec_iterator_methods",),
        "chunk_while": ("_handle_vec_iterator_methods",),
        "group_by": ("_handle_vec_iterator_methods",),
        "tally": ("_handle_vec_iterator_methods",),
        "interleave": ("_handle_vec_iterator_methods",),
        "dedup_by": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "dedup_by_key": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "drain": (
            "_handle_collection_methods",
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "ends_with": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "entry": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "enumerate": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "eq_ignore_ascii_case": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "extend": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "extend_from_slice": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "extract_if": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "fill": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "fill_with": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "filter": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "take_while": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "skip_while": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "collect": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "find": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "first": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "first_key_value": ("_handle_collection_methods",),
        "count": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "flat_map": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "intersperse": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "flatten": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "fold": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "get": (
            "_handle_collection_methods",
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "get_key_value": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "get_mut": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "insert": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "into_keys": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "into_values": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "is_alphabetic": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_alphanumeric": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_alphabetic": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_alphanumeric": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_control": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_digit": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_hexdigit": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_lowercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_punctuation": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_uppercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_ascii_whitespace": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_char_boundary": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_control": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_empty": (
            "_handle_collection_methods",
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_lowercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_numeric": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_sorted": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "is_subset": ("_handle_collection_methods",),
        "is_sorted_by": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "is_sorted_by_key": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "is_uppercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "is_whitespace": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "iter": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "iter_mut": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "abs": ("_handle_numeric_methods", "_handle_tail_methods"),
        "acos": ("_handle_numeric_methods", "_handle_tail_methods"),
        "acosh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "asin": ("_handle_numeric_methods", "_handle_tail_methods"),
        "asinh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "atan": ("_handle_numeric_methods", "_handle_tail_methods"),
        "atanh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "at": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "cbrt": ("_handle_numeric_methods", "_handle_tail_methods"),
        "ceil": ("_handle_numeric_methods", "_handle_tail_methods"),
        "checked_add": ("_handle_numeric_methods", "_handle_tail_methods"),
        "checked_mul": ("_handle_numeric_methods", "_handle_tail_methods"),
        "checked_sub": ("_handle_numeric_methods", "_handle_tail_methods"),
        "floor": ("_handle_numeric_methods", "_handle_tail_methods"),
        "clamp": ("_handle_numeric_methods", "_handle_tail_methods"),
        "cos": ("_handle_numeric_methods", "_handle_tail_methods"),
        "cosh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "every": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "exp": ("_handle_numeric_methods", "_handle_tail_methods"),
        "find_last": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "find_last_index": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "hypot": ("_handle_numeric_methods", "_handle_tail_methods"),
        "drop": (
            "_handle_iterator_helpers",
            "_handle_tail_methods",
        ),
        "take": (
            "_handle_iterator_helpers",
            "_handle_tail_methods",
        ),
        "to_array": (
            "_handle_iterator_helpers",
            "_handle_tail_methods",
        ),
        "includes": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "index_of": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "last_index_of": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "log": ("_handle_numeric_methods", "_handle_tail_methods"),
        "log10": ("_handle_numeric_methods", "_handle_tail_methods"),
        "log2": ("_handle_numeric_methods", "_handle_tail_methods"),
        "pow": ("_handle_numeric_methods", "_handle_tail_methods"),
        "reduce_right": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "round": ("_handle_numeric_methods", "_handle_tail_methods"),
        "sign": ("_handle_numeric_methods", "_handle_tail_methods"),
        "sin": ("_handle_numeric_methods", "_handle_tail_methods"),
        "sinh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "slice": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "sqrt": ("_handle_numeric_methods", "_handle_tail_methods"),
        "tan": ("_handle_numeric_methods", "_handle_tail_methods"),
        "tanh": ("_handle_numeric_methods", "_handle_tail_methods"),
        "to_exponential": (
            "_handle_numeric_methods",
            "_handle_tail_methods",
        ),
        "to_fixed": (
            "_handle_numeric_methods",
            "_handle_tail_methods",
        ),
        "to_precision": (
            "_handle_numeric_methods",
            "_handle_tail_methods",
        ),
        "to_reversed": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "to_sorted": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "to_string_base": (
            "_handle_numeric_methods",
            "_handle_tail_methods",
        ),
        "trunc": ("_handle_numeric_methods", "_handle_tail_methods"),
        "wrapping_add": ("_handle_numeric_methods", "_handle_tail_methods"),
        "wrapping_mul": ("_handle_numeric_methods", "_handle_tail_methods"),
        "wrapping_sub": ("_handle_numeric_methods", "_handle_tail_methods"),
        "with_index": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "char_at": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "pad_start": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "pad_end": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "to_lower": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "to_upper": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "replace_all": (
            "_handle_polymorphic_methods",
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "join": (
            "_handle_sequence_alias_methods",
            "_handle_tail_methods",
        ),
        "keys": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "last": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "len": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "len_utf16": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "len_utf8": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "lines": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "map": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "map_err": (
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "matches": ("_handle_tail_methods",),
        "max": (
            "_handle_numeric_methods",
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "min": (
            "_handle_numeric_methods",
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "or": (
            "_handle_collection_methods",
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "parse": ("_handle_tail_methods",),
        "partition": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "partition_point": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "pop": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "pop_first": ("_handle_collection_methods",),
        "position": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "product": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "push": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "range": ("_handle_collection_methods",),
        "rchunks": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "rchunks_exact": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "remove": (
            "_handle_collection_methods",
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "remove_entry": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "repeat": ("_handle_tail_methods",),
        "replace": ("_handle_tail_methods",),
        "replacen": ("_handle_tail_methods",),
        "resize": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "resize_with": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "retain": (
            "_handle_collection_methods",
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "rev": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "rfind": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "rmatches": ("_handle_tail_methods",),
        "rotate_left": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "rotate_right": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "rsplit": ("_handle_tail_methods",),
        "rsplit_once": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "rsplit_terminator": ("_handle_tail_methods",),
        "rsplitn": ("_handle_tail_methods",),
        "skip": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "sort_by": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "sort_by_key": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "sort_unstable": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "sort_unstable_by": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "sort_unstable_by_key": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "split": ("_handle_tail_methods",),
        "split_at": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "split_first": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "split_last": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "split_off": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "split_once": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "split_terminator": ("_handle_tail_methods",),
        "split_whitespace": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "splitn": ("_handle_tail_methods",),
        "starts_with": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "step_by": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "strip_prefix": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "strip_suffix": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "sum": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "swap": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "swap_with_slice": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "swap_remove": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "to_ascii_lowercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "to_ascii_uppercase": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "to_digit": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "to_lowercase": ("_handle_tail_methods",),
        "to_string": ("_handle_tail_methods",),
        "to_uppercase": ("_handle_tail_methods",),
        "to_vec": ("_handle_tail_methods",),
        "trim": ("_handle_tail_methods",),
        "trim_end": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "trim_end_matches": ("_handle_tail_methods",),
        "trim_matches": ("_handle_tail_methods",),
        "trim_start": (
            "_handle_string_char_methods",
            "_handle_tail_methods",
        ),
        "trim_start_matches": ("_handle_tail_methods",),
        "truncate": (
            "_handle_vec_mutation_methods",
            "_handle_tail_methods",
        ),
        "unwrap": (
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "unwrap_or": (
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "unwrap_or_else": (
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "values": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "values_mut": (
            "_handle_collection_methods",
            "_handle_tail_methods",
        ),
        "windows": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
        "xor": (
            "_handle_option_result_methods",
            "_handle_tail_methods",
        ),
        "zip": (
            "_handle_vec_iterator_methods",
            "_handle_tail_methods",
        ),
    }

    def _handle_collection_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        if self._is_hashmap_expr(e.receiver):
            if e.method == "insert" and len(e.args) == 2:
                return ast.Call(
                    func=ast.Name(id="_map_insert", ctx=ast.Load()),
                    args=[
                        recv,
                        self.translate_expr(e.args[0]),
                        self.translate_expr(e.args[1]),
                    ],
                    keywords=[],
                )
            if e.method == "get" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_get", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "get_mut" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_get_mut", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "remove" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_remove", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "retain" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_retain", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "contains_key" and len(e.args) == 1:
                return ast.Compare(
                    left=self.translate_expr(e.args[0]),
                    ops=[ast.In()],
                    comparators=[recv],
                )
            if e.method == "entry" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_entry", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "keys" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_keys", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "into_keys" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_keys", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "into_values" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_values", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "values" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_values", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "iter" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_iter", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "iter_mut" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_iter_mut", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "values_mut" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_values_mut", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "drain" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_map_drain", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "extend" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_extend", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "get_key_value" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_get_key_value", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "remove_entry" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_map_remove_entry", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
        if self._is_hashset_expr(e.receiver):
            if e.method == "insert" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_hashset_insert", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "contains" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_hashset_contains", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "remove" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_hashset_remove", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "get_mut" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_hashset_get_mut", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "len" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_hashset_len", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "is_empty" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_hashset_is_empty", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "iter" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_hashset_iter", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "is_subset" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_hashset_is_subset", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
        if self._is_btreemap_expr(e.receiver):
            if e.method == "insert" and len(e.args) == 2:
                return ast.Call(
                    func=ast.Name(id="_btreemap_insert", ctx=ast.Load()),
                    args=[
                        recv,
                        self.translate_expr(e.args[0]),
                        self.translate_expr(e.args[1]),
                    ],
                    keywords=[],
                )
            if e.method == "get" and len(e.args) == 1:
                v = ast.Call(
                    func=ast.Name(id="_btreemap_get", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
                # return Option-like for parity? but easier to return value/None; keep simple
                return v
            if e.method == "remove" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_btreemap_remove", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "contains_key" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_btreemap_contains", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "len" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_len", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "is_empty" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_is_empty", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "keys" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_keys", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "values" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_values", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "iter" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_iter", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "entry" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_btreemap_entry", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "get_mut" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_btreemap_get_mut", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "first_key_value" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_first_key_value", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "pop_first" and not e.args:
                return ast.Call(
                    func=ast.Name(id="_btreemap_pop_first", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "range" and len(e.args) == 1:
                return ast.Call(
                    func=ast.Name(id="_btreemap_range", ctx=ast.Load()),
                    args=[recv, *self._translate_range_args(e.args[0], e.method)],
                    keywords=[],
                )
        if (
            e.method == "and"
            and len(e.args) == 1
            and self._option_result_type(e.receiver) == "Result"
        ):
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="and_",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        if (
            e.method == "or"
            and len(e.args) == 1
            and self._option_result_type(e.receiver) == "Result"
        ):
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="or_",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        return None

    def _handle_option_result_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        if e.method == "map_err" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="map_err",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "unwrap" and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="unwrap",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if e.method == "unwrap_or" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="unwrap_or",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "unwrap_or_else" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="unwrap_or_else",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("and", "or", "xor") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(
                    id=f"_option_{e.method}",
                    ctx=ast.Load(),
                ),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        return None

    def _handle_vec_iterator_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        if e.method in ("windows", "chunks") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(
                    id=f"_vec_{e.method}",
                    ctx=ast.Load(),
                ),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "drop_while" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_drop_while", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("each_cons", "each_slice") and len(e.args) == 1:
            count = e.args[0]
            if isinstance(count, LitInt) and count.value <= 0:
                from backends.errors import CallableArgError

                raise CallableArgError(
                    f"`{e.method}({count.value})` needs a positive size",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            return ast.Call(
                func=ast.Name(id=f"_vec_{e.method}", ctx=ast.Load()),
                args=[recv, self.translate_expr(count)],
                keywords=[],
            )
        if e.method == "chunk_while" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_chunk_while", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "group_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_group_by", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "tally" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_tally", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "interleave" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_interleave", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "chunks_exact" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_chunks_exact", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "rchunks" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_rchunks", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "rchunks_exact" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_rchunks_exact", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "concat" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_concat", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "swap_remove" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_swap_remove", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "dedup_by_key" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_dedup_by_key", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "is_sorted_by_key" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_is_sorted_by_key", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "position" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_position", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "any" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_any", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "all" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_all", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "min" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_min", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "max" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_max", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "sum" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_sum", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "count" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_count", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "count" and not e.args:
            # `count()` never takes an argument in this language, so an
            # argument-less call is a length, even when python's own range
            # object would have offered a two-argument `count`.
            return ast.Call(
                func=ast.Name(id="_rust_len", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if (
            e.method == "flat_map"
            and len(e.args) == 1
            and self._is_vec_expr(e.receiver)
        ):
            return ast.Call(
                func=ast.Name(id="_vec_flat_map", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if (
            e.method == "intersperse"
            and len(e.args) == 1
            and self._is_vec_expr(e.receiver)
        ):
            return ast.Call(
                func=ast.Name(id="_vec_intersperse", ctx=ast.Load()),
                args=[self.translate_expr(e.args[0]), recv],
                keywords=[],
            )
        if e.method == "product" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_product", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "rev" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_rev", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "skip" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_skip", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "enumerate" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_enumerate", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "zip" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_zip", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "flatten" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_flatten", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "chain" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_chain", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "step_by" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_step_by", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "split_first" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_split_first", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "split_last" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_split_last", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        return None

    def _translate_range_args(self, expr: Expr, method: str) -> list[ast.expr]:
        if not isinstance(expr, Range):
            raise TranslateError(
                f"{method} expects a range",
                getattr(expr, "line", 0),
                getattr(expr, "col", 0),
            )
        return [
            self.translate_opt_expr(expr.start) or ast.Constant(value=None),
            self.translate_opt_expr(expr.end) or ast.Constant(value=None),
            ast.Constant(value=expr.inclusive),
        ]

    def _translate_single_param_closure(self, e: MethodCall) -> ast.expr:
        closure = e.args[0]
        if (
            not isinstance(closure, Closure)
            or len(closure.params) != 1
            or not isinstance(closure.params[0][0], PatIdent)
        ):
            raise TranslateError(
                f"{e.method} expects a single identifier parameter",
                e.line,
                e.col,
            )
        return self._translate_closure(closure)

    def _handle_vec_mutation_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        if e.method == "push" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            elem = (
                self._vec_dyn_bindings.get(e.receiver.name)
                if isinstance(e.receiver, Ident)
                else None
            )
            pushed = (
                self._lower_to_type(e.args[0], elem)
                if elem is not None
                else self.translate_expr(e.args[0])
            )
            return ast.Call(
                func=ast.Name(id="_vec_push", ctx=ast.Load()),
                args=[recv, pushed],
                keywords=[],
            )
        if e.method == "pop" and not e.args and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_pop", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "retain" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_retain", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "dedup" and not e.args:
            return ast.Call(
                func=ast.Name(id="_vec_dedup", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "dedup_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_dedup_by", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "binary_search" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_binary_search", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "binary_search_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_binary_search_by", ctx=ast.Load()),
                args=[recv, self._translate_single_param_closure(e)],
                keywords=[],
            )
        if e.method == "binary_search_by_key" and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_vec_binary_search_by_key", ctx=ast.Load()),
                args=[
                    recv,
                    self._translate_closure(e.args[0]),
                    self.translate_expr(e.args[1]),
                ],
                keywords=[],
            )
        if e.method == "drain" and len(e.args) == 1 and self._is_vec_expr(e.receiver):
            return ast.Call(
                func=ast.Name(id="_vec_drain", ctx=ast.Load()),
                args=[recv, *self._translate_range_args(e.args[0], e.method)],
                keywords=[],
            )
        if e.method == "extract_if" and len(e.args) in (1, 2):
            closure = e.args[-1]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                raise TranslateError(
                    "extract_if expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            range_args = (
                [
                    ast.Constant(value=None),
                    ast.Constant(value=None),
                    ast.Constant(value=False),
                ]
                if len(e.args) == 1
                else self._translate_range_args(e.args[0], e.method)
            )
            return ast.Call(
                func=ast.Name(id="_vec_extract_if", ctx=ast.Load()),
                args=[recv, *range_args, self._translate_closure(closure)],
                keywords=[],
            )
        if e.method == "fill_with" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_fill_with", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "partition_point" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_partition_point", ctx=ast.Load()),
                args=[recv, self._translate_single_param_closure(e)],
                keywords=[],
            )
        if e.method == "resize_with" and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_vec_resize_with", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    self.translate_expr(e.args[1]),
                ],
                keywords=[],
            )
        if e.method == "sort_unstable_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="sort", ctx=ast.Load()),
                args=[],
                keywords=[
                    ast.keyword(
                        arg="key",
                        value=ast.Call(
                            func=ast.Name(id="_cmp_to_key", ctx=ast.Load()),
                            args=[self.translate_expr(e.args[0])],
                            keywords=[],
                        ),
                    ),
                ],
            )
        if e.method == "swap_with_slice" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_swap_with_slice", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "split_at" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_split_at", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "is_sorted_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_is_sorted_by", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "remove" and len(e.args) == 1:
            # `Vec::remove` takes an index and python's list.pop matches it, but
            # a bitset, a linked list and a deque all remove by value. One
            # helper decides from the value it was handed, so no type
            # annotation is needed at the call site.
            return ast.Call(
                func=ast.Name(id="_seq_remove", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "fold" and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_reduce", ctx=ast.Load()),
                args=[
                    self.translate_expr(e.args[1]),
                    recv,
                    self.translate_expr(e.args[0]),
                ],
                keywords=[],
            )
        if e.method == "map" and len(e.args) == 1:
            option_kind = self._option_result_type(e.receiver)
            closure = e.args[0]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                receiver_name = option_kind or "Vec"
                raise TranslateError(
                    f"{receiver_name}.map expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            if option_kind is not None:
                return ast.Call(
                    func=ast.Attribute(
                        value=recv,
                        attr="map",
                        ctx=ast.Load(),
                    ),
                    args=[self.translate_expr(closure)],
                    keywords=[],
                )
            target = ast.Name(
                id=closure.params[0][0].name,
                ctx=ast.Store(),
            )
            method_ref = self._method_ref_body(closure, [target.id])
            if method_ref is not None:
                body = self._member_ref_expr(
                    target.id, method_ref[1], self._element_type_name(e.receiver)
                )
            else:
                body = (
                    self.translate_expr(closure.body.tail)
                    if isinstance(closure.body, Block) and closure.body.tail is not None
                    else self.translate_expr(closure.body)
                )
            if self._is_iterator_expr(e.receiver):
                return ast.GeneratorExp(
                    elt=body,
                    generators=[
                        ast.comprehension(
                            target=target,
                            iter=recv,
                            ifs=[],
                            is_async=0,
                        ),
                    ],
                )
            return ast.ListComp(
                elt=body,
                generators=[
                    ast.comprehension(
                        target=target,
                        iter=recv,
                        ifs=[],
                        is_async=0,
                    ),
                ],
            )
        if e.method == "filter" and len(e.args) == 1:
            closure = e.args[0]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                raise TranslateError(
                    "filter expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            return ast.Call(
                func=ast.Name(id="_filter", ctx=ast.Load()),
                args=[recv, self._translate_closure(closure)],
                keywords=[],
            )
        if e.method in {"take_while", "skip_while"} and len(e.args) == 1:
            closure = e.args[0]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                raise TranslateError(
                    f"{e.method} expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            helper = "_take_while" if e.method == "take_while" else "_skip_while"
            return ast.Call(
                func=ast.Name(id=helper, ctx=ast.Load()),
                args=[recv, self._translate_closure(closure)],
                keywords=[],
            )
        if e.method == "collect" and not e.args:
            return ast.Call(
                func=ast.Name(id="_collect", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "partition" and len(e.args) == 1:
            closure = e.args[0]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                raise TranslateError(
                    "partition expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            return ast.Call(
                func=ast.Name(id="_vec_partition", ctx=ast.Load()),
                args=[recv, self._translate_closure(closure)],
                keywords=[],
            )
        if e.method in ("sort_by_key", "sort_unstable_by_key") and len(e.args) == 1:
            closure = e.args[0]
            if (
                not isinstance(closure, Closure)
                or len(closure.params) != 1
                or not isinstance(closure.params[0][0], PatIdent)
            ):
                raise TranslateError(
                    f"{e.method} expects a single identifier parameter",
                    e.line,
                    e.col,
                )
            return ast.Call(
                func=ast.Attribute(value=recv, attr="sort", ctx=ast.Load()),
                args=[],
                keywords=[
                    ast.keyword(
                        arg="key",
                        value=self._translate_closure(closure),
                    ),
                ],
            )
        if e.method == "is_sorted" and not e.args:
            return ast.Compare(
                left=recv,
                ops=[ast.Eq()],
                comparators=[
                    ast.Call(
                        func=ast.Name(id="sorted", ctx=ast.Load()),
                        args=[recv],
                        keywords=[],
                    ),
                ],
            )
        if e.method == "sort_by" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="sort",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[
                    ast.keyword(
                        arg="key",
                        value=ast.Call(
                            func=ast.Name(
                                id="_cmp_to_key",
                                ctx=ast.Load(),
                            ),
                            args=[self.translate_expr(e.args[0])],
                            keywords=[],
                        ),
                    ),
                ],
            )
        if e.method == "contains" and len(e.args) == 1:
            return ast.Compare(
                left=self.translate_expr(e.args[0]),
                ops=[ast.In()],
                comparators=[recv],
            )
        if e.method in ("first", "last") and not e.args:
            index = ast.Constant(value=0 if e.method == "first" else -1)
            return ast.IfExp(
                test=ast.Compare(
                    left=ast.Call(
                        func=ast.Name(id="len", ctx=ast.Load()),
                        args=[recv],
                        keywords=[],
                    ),
                    ops=[ast.Gt()],
                    comparators=[ast.Constant(value=0)],
                ),
                body=ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_Option", ctx=ast.Load()),
                        attr="some",
                        ctx=ast.Load(),
                    ),
                    args=[
                        ast.Subscript(
                            value=recv,
                            slice=index,
                            ctx=ast.Load(),
                        )
                    ],
                    keywords=[],
                ),
                orelse=ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_Option", ctx=ast.Load()),
                        attr="none",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                ),
            )
        if e.method == "get" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_lookup", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "find" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_find", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "rfind" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_rfind", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("strip_prefix", "strip_suffix") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_strip", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                ],
                keywords=[
                    ast.keyword(
                        arg="prefix",
                        value=ast.Constant(
                            value=e.method == "strip_prefix",
                        ),
                    ),
                ],
            )
        if e.method in ("split_once", "rsplit_once") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_split_once", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                ],
                keywords=[
                    ast.keyword(
                        arg="reverse",
                        value=ast.Constant(value=e.method == "rsplit_once"),
                    ),
                ],
            )
        if e.method == "truncate" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_truncate", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("rotate_left", "rotate_right") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_rotate", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    ast.Constant(value=e.method == "rotate_right"),
                ],
                keywords=[],
            )
        if e.method == "fill" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_fill", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "swap" and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_vec_swap", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    self.translate_expr(e.args[1]),
                ],
                keywords=[],
            )
        if e.method == "extend_from_slice" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(
                    id="_vec_extend_from_slice",
                    ctx=ast.Load(),
                ),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "resize" and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_vec_resize", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    self.translate_expr(e.args[1]),
                ],
                keywords=[],
            )
        if e.method == "split_off" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_vec_split_off", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        return None

    def _string_method_call(self, e: MethodCall, recv: ast.expr) -> ast.expr | None:
        """Lower a String method that has a dedicated byte-aware helper."""

        def call(name: str, args: list[ast.expr], **keywords: ast.expr) -> ast.expr:
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=args,
                keywords=[
                    ast.keyword(arg=key, value=value) for key, value in keywords.items()
                ],
            )

        if e.method == "replace_range" and len(e.args) == 2:
            return call(
                "_string_replace_range",
                [
                    recv,
                    *self._translate_range_args(e.args[0], e.method),
                    self.translate_expr(e.args[1]),
                ],
            )
        if e.method == "insert_str" and len(e.args) == 2:
            return call(
                "_string_insert_str",
                [recv, self.translate_expr(e.args[0]), self.translate_expr(e.args[1])],
            )
        if e.method == "insert" and len(e.args) == 2:
            return call(
                "_string_insert",
                [recv, self.translate_expr(e.args[0]), self.translate_expr(e.args[1])],
            )
        if e.method == "remove" and len(e.args) == 1:
            return call(
                "_string_remove",
                [recv, self.translate_expr(e.args[0])],
            )
        if e.method == "truncate" and len(e.args) == 1:
            return call(
                "_string_truncate",
                [recv, self.translate_expr(e.args[0])],
            )
        if e.method == "split_at" and len(e.args) == 1:
            return call(
                "_string_split_at",
                [recv, self.translate_expr(e.args[0])],
            )
        if e.method == "split_off" and len(e.args) == 1:
            return call(
                "_string_split_off",
                [recv, self.translate_expr(e.args[0])],
            )
        if e.method == "retain" and len(e.args) == 1:
            return call(
                "_string_retain",
                [recv, self._translate_single_param_closure(e)],
            )
        if e.method in ("match_indices", "rmatch_indices") and len(e.args) == 1:
            return call(
                "_string_match_indices",
                [recv, self.translate_expr(e.args[0])],
                reverse=ast.Constant(value=e.method == "rmatch_indices"),
            )
        if e.method in ("split_inclusive", "rsplit_inclusive") and len(e.args) == 1:
            return call(
                "_string_split_inclusive",
                [recv, self.translate_expr(e.args[0])],
                reverse=ast.Constant(value=e.method == "rsplit_inclusive"),
            )
        if e.method == "slice" and 1 <= len(e.args) <= 2:
            return call(
                "_string_slice",
                [recv, self.translate_expr(e.args[0])]
                + ([self.translate_expr(e.args[1])] if len(e.args) == 2 else []),
            )
        if e.method in ("index_of", "last_index_of") and len(e.args) == 1:
            return call(f"_string_{e.method}", [recv, self.translate_expr(e.args[0])])
        if e.method == "includes" and len(e.args) == 1:
            return call("_string_includes", [recv, self.translate_expr(e.args[0])])
        if e.method == "concat" and len(e.args) == 1:
            return ast.BinOp(
                left=recv,
                op=ast.Add(),
                right=self.translate_expr(e.args[0]),
            )
        if e.method == "replace_all" and len(e.args) == 2:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="replace", ctx=ast.Load()),
                args=[self.translate_expr(a) for a in e.args],
                keywords=[],
            )
        if e.method == "char_at" and len(e.args) == 1:
            return call("_string_char_at", [recv, self.translate_expr(e.args[0])])
        if e.method in ("pad_start", "pad_end") and 1 <= len(e.args) <= 2:
            return call(
                "_string_pad",
                [recv, self.translate_expr(e.args[0])]
                + ([self.translate_expr(e.args[1])] if len(e.args) == 2 else []),
                start=ast.Constant(value=e.method == "pad_start"),
            )
        if e.method in ("to_lower", "to_upper") and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="lower" if e.method == "to_lower" else "upper",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        return None

    def _handle_string_methods(self, e: MethodCall, recv: ast.expr) -> ast.expr | None:
        if not self._is_string_expr(e.receiver):
            return None
        return self._string_method_call(e, recv)

    def _string_mutation_call(self, e: MethodCall) -> tuple[str, ast.expr, bool] | None:
        if not isinstance(e.receiver, Ident):
            return None
        if not self._is_string_expr(e.receiver) or e.method not in _STRING_MUTATORS:
            return None
        helper = self._string_method_call(
            e, ast.Name(id=e.receiver.name, ctx=ast.Load())
        )
        if helper is None:
            return None
        return e.receiver.name, helper, e.method in _STRING_VALUE_MUTATORS

    def _lower_string_mutation(
        self, e: MethodCall
    ) -> tuple[list[ast.stmt], ast.expr] | None:
        mutation = self._string_mutation_call(e)
        if mutation is None:
            return None
        name, helper, has_value = mutation
        temp_name = f"_polyglot_string_mut_{self._temp_counter}"
        self._temp_counter += 1
        temp = ast.Name(id=temp_name, ctx=ast.Load())
        target = ast.Name(id=name, ctx=ast.Store())
        rebound_value: ast.expr = (
            ast.Subscript(value=temp, slice=ast.Constant(value=0), ctx=ast.Load())
            if has_value
            else temp
        )
        statements: list[ast.stmt] = [
            ast.Assign(targets=[ast.Name(id=temp_name, ctx=ast.Store())], value=helper),
            ast.Assign(targets=[target], value=rebound_value),
        ]
        result: ast.expr = (
            ast.Subscript(value=temp, slice=ast.Constant(value=1), ctx=ast.Load())
            if has_value
            else temp
        )
        return statements, result

    def _handle_iterator_helpers(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        """The three iterator helpers that read from either a chain or a list.

        `take` and `drop` keep pulling lazily from whatever they are given, so
        a generator source is consumed only as far as asked; the result is a
        list, which is what a following `.collect()` would produce anyway.
        """
        if not (self._is_vec_expr(e.receiver) or self._is_iterator_expr(e.receiver)):
            return None

        def call(name: str, args: list[ast.expr]) -> ast.expr:
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()), args=args, keywords=[]
            )

        if e.method in ("take", "drop") and len(e.args) == 1:
            return call(f"_iter_{e.method}", [recv, self.translate_expr(e.args[0])])
        if e.method == "to_array" and not e.args:
            return call("_iter_to_array", [recv])
        return None

    def _handle_polymorphic_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        """Names whose meaning is fixed at run time, not by the declared type.

        A binding with no annotation has no type here, so ``slice`` on it has
        to ask the value itself whether it is text or a sequence.
        """
        if self._is_vec_expr(e.receiver) or self._is_string_expr(e.receiver):
            return None

        def call(name: str, args: list[ast.expr], **keywords: ast.expr) -> ast.expr:
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=args,
                keywords=[
                    ast.keyword(arg=key, value=value) for key, value in keywords.items()
                ],
            )

        args = [self.translate_expr(a) for a in e.args]
        if e.method == "slice" and 1 <= len(args) <= 2:
            return call("_poly_slice", [recv, *args])
        if e.method in ("index_of", "last_index_of") and 1 <= len(args) <= 2:
            return call(f"_poly_{e.method}", [recv, *args])
        if e.method == "includes" and len(args) == 1:
            return call("_poly_includes", [recv, *args])
        if e.method == "at" and len(args) == 1:
            return call("_poly_at", [recv, *args])
        if e.method == "concat" and len(args) == 1:
            return call("_poly_concat", [recv, *args])
        if e.method == "replace_all" and len(args) == 2:
            return call("_poly_replace_all", [recv, *args])
        if e.method == "char_at" and len(args) == 1:
            return call("_poly_char_at", [recv, *args])
        if e.method in ("pad_start", "pad_end") and 1 <= len(args) <= 2:
            return call(
                "_poly_pad",
                [recv, *args],
                start=ast.Constant(value=e.method == "pad_start"),
            )
        if e.method in ("to_lower", "to_upper") and not args:
            return call(
                "_poly_lower" if e.method == "to_lower" else "_poly_upper", [recv]
            )
        return None

    def _handle_sequence_alias_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        """Sequence methods shared by the JS and Rust spellings.

        A receiver that is not a sequence is left alone, so ``join`` on a
        string separator still lowers through the tail handler.
        """
        if not self._is_vec_expr(e.receiver):
            return None

        def call(name: str, args: list[ast.expr], **keywords: ast.expr) -> ast.expr:
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=args,
                keywords=[
                    ast.keyword(arg=key, value=value) for key, value in keywords.items()
                ],
            )

        if e.method == "at" and len(e.args) == 1:
            return call("_vec_at", [recv, self.translate_expr(e.args[0])])
        if e.method == "slice" and 1 <= len(e.args) <= 2:
            return call(
                "_vec_slice",
                [recv, self.translate_expr(e.args[0])]
                + ([self.translate_expr(e.args[1])] if len(e.args) == 2 else []),
            )
        if e.method in ("to_reversed", "to_sorted") and not e.args:
            return call(f"_vec_{e.method}", [recv])
        if e.method == "with_index" and len(e.args) == 2:
            return call(
                "_vec_with_index",
                [recv, *[self.translate_expr(a) for a in e.args]],
            )
        if e.method == "concat" and len(e.args) == 1:
            return call("_vec_concat", [recv, self.translate_expr(e.args[0])])
        if e.method == "join":
            separator = self.translate_expr(e.args[0]) if e.args else ast.Constant("")
            return call("_vec_join", [recv, separator])
        if (
            e.method in ("includes", "index_of", "last_index_of")
            and 1 <= len(e.args) <= 2
        ):
            return call(
                f"_vec_{e.method}",
                [recv, *[self.translate_expr(a) for a in e.args]],
            )
        if e.method == "every" and len(e.args) == 1:
            return call("_vec_every", [recv, self._translate_single_param_closure(e)])
        if e.method == "find_last" and len(e.args) == 1:
            return call(
                "_vec_find_last", [recv, self._translate_single_param_closure(e)]
            )
        if e.method == "find_last_index" and len(e.args) == 1:
            return call(
                "_vec_find_last_index", [recv, self._translate_single_param_closure(e)]
            )
        if e.method == "reduce_right" and 1 <= len(e.args) <= 2:
            return call(
                "_vec_reduce_right",
                [recv, *[self.translate_expr(a) for a in e.args]],
            )
        return None

    def _handle_numeric_methods(self, e: MethodCall, recv: ast.expr) -> ast.expr | None:
        """Scalar maths, shared by the integer and float receivers.

        A sequence receiver is not a number, so ``min``/``max`` on a ``Vec``
        keep their own handlers.
        """
        if self._is_vec_expr(e.receiver) or self._is_string_expr(e.receiver):
            return None

        def helper(name: str, args: list[ast.expr]) -> ast.expr:
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()), args=args, keywords=[]
            )

        def host(name: str, args: list[ast.expr]) -> ast.expr:
            return ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="_math", ctx=ast.Load()),
                    attr=name,
                    ctx=ast.Load(),
                ),
                args=args,
                keywords=[],
            )

        translated = lambda: [self.translate_expr(a) for a in e.args]

        if e.method == "abs" and not e.args:
            return helper("abs", [recv])
        if e.method == "sign" and not e.args:
            return helper("_number_sign", [recv])
        if e.method == "clamp" and len(e.args) == 2:
            return helper("_number_clamp", [recv, *translated()])
        if (
            e.method
            in {
                "floor",
                "ceil",
                "trunc",
                "sqrt",
                "cbrt",
                "exp",
                "log",
                "log2",
                "log10",
                "sin",
                "cos",
                "tan",
                "asin",
                "acos",
                "atan",
                "sinh",
                "cosh",
                "tanh",
                "asinh",
                "acosh",
                "atanh",
            }
            and not e.args
        ):
            return host(e.method, [recv])
        if e.method == "round" and not e.args:
            return host(
                "floor", [ast.BinOp(left=recv, op=ast.Add(), right=ast.Constant(0.5))]
            )
        if e.method == "pow" and len(e.args) == 1:
            return host("pow", [recv, *translated()])
        if e.method == "hypot" and len(e.args) == 1:
            return host("hypot", [recv, *translated()])
        if e.method in ("min", "max") and len(e.args) == 1:
            return helper(f"_number_{e.method}", [recv, *translated()])
        if (
            e.method
            in (
                "checked_add",
                "checked_sub",
                "checked_mul",
                "wrapping_add",
                "wrapping_sub",
                "wrapping_mul",
            )
            and len(e.args) == 1
        ):
            return helper(f"_number_{e.method}", [recv, *translated()])
        if e.method == "to_string_base" and len(e.args) == 1:
            return helper("_number_to_base", [recv, *translated()])
        if e.method == "to_fixed" and len(e.args) == 1:
            return helper("_number_to_fixed", [recv, *translated()])
        if e.method == "to_exponential" and len(e.args) == 1:
            return helper("_number_to_exponential", [recv, *translated()])
        if e.method == "to_precision" and len(e.args) == 1:
            return helper("_number_to_precision", [recv, *translated()])
        return None

    def _handle_string_char_methods(
        self, e: MethodCall, recv: ast.expr
    ) -> ast.expr | None:
        if e.method in ("starts_with", "ends_with") and len(e.args) == 1:
            argument = self.translate_expr(e.args[0])
            if self._is_vec_expr(e.receiver):
                return ast.Call(
                    func=ast.Name(
                        id=f"_vec_{e.method}",
                        ctx=ast.Load(),
                    ),
                    args=[recv, argument],
                    keywords=[],
                )
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="startswith" if e.method == "starts_with" else "endswith",
                    ctx=ast.Load(),
                ),
                args=[argument],
                keywords=[],
            )
        if e.method in ("trim_start", "trim_end") and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="lstrip" if e.method == "trim_start" else "rstrip",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if e.method == "is_ascii" and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="isascii",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if e.method == "lines" and not e.args:
            return ast.Call(
                func=ast.Name(id="_string_lines", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "split_whitespace" and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="split",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if e.method == "sort_unstable" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="sort", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "as_bytes" and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="encode",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if e.method == "is_char_boundary" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(
                    id="_string_is_char_boundary",
                    ctx=ast.Load(),
                ),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "is_alphabetic" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="isalpha", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "is_numeric" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="isnumeric", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "is_alphanumeric" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="isalnum", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "is_whitespace" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="isspace", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "is_uppercase" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="isupper", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "is_lowercase" and not e.args:
            return ast.Call(
                func=ast.Attribute(value=recv, attr="islower", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        if e.method == "to_digit" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_char_to_digit", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "is_ascii_alphabetic" and not e.args:
            return ast.Call(
                func=ast.Name(id="_char_is_ascii_alphabetic", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_digit" and not e.args:
            return ast.Call(
                func=ast.Name(id="_char_is_ascii_digit", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_alphanumeric" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_alphanumeric",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_whitespace" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_whitespace",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_uppercase" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_uppercase",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_lowercase" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_lowercase",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_punctuation" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_punctuation",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "len_utf8" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_len_utf8",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "len_utf16" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_len_utf16",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_control" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_control",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_ascii_hexdigit" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_hexdigit",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "eq_ignore_ascii_case" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(
                    id="_char_eq_ignore_ascii_case",
                    ctx=ast.Load(),
                ),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "is_ascii_control" and not e.args:
            return ast.Call(
                func=ast.Name(
                    id="_char_is_ascii_control",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method in ("to_ascii_lowercase", "to_ascii_uppercase") and not e.args:
            return ast.Call(
                func=ast.Name(
                    id=f"_string_{e.method}",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "is_empty" and not e.args:
            return ast.Compare(
                left=ast.Call(
                    func=ast.Name(id="len", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                ),
                ops=[ast.Eq()],
                comparators=[ast.Constant(value=0)],
            )
        return None

    def _handle_tail_methods(self, e: MethodCall, recv: ast.expr) -> ast.expr | None:
        if e.method == "freeze" and not e.args:
            # `set.freeze()` is the one spelling that turns a mutable set into
            # a hashable one, so the call site says which of the two it holds.
            return ast.Call(
                func=ast.Name(id="_FrozenSet", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method in {"is_nan", "is_infinite", "is_finite"} and not e.args:
            # `NaN == NaN` is false, so the predicate cannot be spelled with a
            # comparison in the source; it maps to a helper that knows the
            # three special values by name.
            return ast.Call(
                func=ast.Name(id=f"_f64_{e.method}", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "repeat" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_repeat", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "clone" and not e.args:
            return ast.Call(
                func=ast.Name(id="_clone", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "as_slice" and not e.args:
            return recv
        if e.method == "to_vec" and not e.args:
            return recv
        if e.method == "len" and not e.args:
            receiver_type = self._known_expr_type(e.receiver)
            if (
                receiver_type is None
                or (receiver_type, "len") not in self._method_return_types
            ):
                return ast.Call(
                    func=ast.Name(id="_rust_len", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
        if e.method == "chars" and not e.args:
            return ast.Call(
                func=ast.Name(id="list", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "char_indices" and not e.args:
            return ast.Call(
                func=ast.Name(id="_string_char_indices", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "trim_matches" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_trim_matches", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("trim_start_matches", "trim_end_matches") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_trim_matches_side", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[
                    ast.keyword(
                        arg="start",
                        value=ast.Constant(
                            value=e.method == "trim_start_matches",
                        ),
                    ),
                ],
            )
        if (
            e.method == "rev"
            and not e.args
            and isinstance(e.receiver, MethodCall)
            and e.receiver.method == "chars"
        ):
            return ast.Call(
                func=ast.Name(id="list", ctx=ast.Load()),
                args=[
                    ast.Call(
                        func=ast.Name(id="reversed", ctx=ast.Load()),
                        args=[recv],
                        keywords=[],
                    )
                ],
                keywords=[],
            )
        if e.method == "bytes" and not e.args:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="encode",
                    ctx=ast.Load(),
                ),
                args=[ast.Constant(value="utf-8")],
                keywords=[],
            )
        if e.method == "to_string" and not e.args:
            return ast.Call(
                func=ast.Name(id="str", ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "parse" and not e.args:
            # `.parse::<f64>()` must float(), not int(); the turbofish is the
            # only place the target type is written.
            target = (
                self._binding_type_name(e.generic_args[0]) if e.generic_args else "i64"
            )
            if target in {"f32", "f64"}:
                constructor = "float"
            elif target in {
                "i8",
                "i16",
                "i32",
                "i64",
                "i128",
                "u8",
                "u16",
                "u32",
                "u64",
                "u128",
                "isize",
                "usize",
            }:
                constructor = "int"
            else:
                raise TranslateError(
                    f"parse target type `{target}` is not supported on the "
                    "Python backend",
                    e.line,
                    e.col,
                )
            if (
                target == "i64"
                and isinstance(e.receiver, LitStr)
                and not is_valid_i64_literal(e.receiver.value)
            ):
                raise InvalidIntegerParseLiteralError(
                    e.receiver.value,
                    e.receiver.line,
                    e.receiver.col,
                    getattr(e.receiver, "span", None),
                )
            return ast.Call(
                func=ast.Name(id=constructor, ctx=ast.Load()),
                args=[recv],
                keywords=[],
            )
        if e.method == "split" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr="split",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("splitn", "rsplitn") and len(e.args) == 2:
            return ast.Call(
                func=ast.Name(id="_string_splitn", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    self.translate_expr(e.args[1]),
                ],
                keywords=[
                    ast.keyword(
                        arg="reverse",
                        value=ast.Constant(value=e.method == "rsplitn"),
                    ),
                ],
            )
        if e.method == "rsplit" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_rsplit", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method in ("matches", "rmatches") and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_matches", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[
                    ast.keyword(
                        arg="reverse",
                        value=ast.Constant(value=e.method == "rmatches"),
                    ),
                ],
            )
        if e.method == "replacen" and len(e.args) == 3:
            return ast.Call(
                func=ast.Name(id="_string_replacen", ctx=ast.Load()),
                args=[
                    recv,
                    self.translate_expr(e.args[0]),
                    self.translate_expr(e.args[1]),
                    self.translate_expr(e.args[2]),
                ],
                keywords=[],
            )
        if e.method == "split_terminator" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_split_terminator", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "rsplit_terminator" and len(e.args) == 1:
            return ast.Call(
                func=ast.Name(id="_string_rsplit_terminator", ctx=ast.Load()),
                args=[recv, self.translate_expr(e.args[0])],
                keywords=[],
            )
        if e.method == "join" and len(e.args) == 1:
            return ast.Call(
                func=ast.Attribute(
                    value=self.translate_expr(e.args[0]),
                    attr="join",
                    ctx=ast.Load(),
                ),
                args=[recv],
                keywords=[],
            )
        if e.method == "trim" and not e.args:
            method = "strip"
            args: list[ast.expr] = []
        elif e.method in ("to_uppercase", "to_lowercase"):
            method = {
                "to_uppercase": "upper",
                "to_lowercase": "lower",
            }[e.method]
            args = []
        elif e.method in ("replace", "starts_with", "ends_with"):
            method = {
                "starts_with": "startswith",
                "ends_with": "endswith",
            }.get(e.method, e.method)
            args = [self.translate_expr(arg) for arg in e.args]
        else:
            method = ""
            args = []
        if method:
            return ast.Call(
                func=ast.Attribute(
                    value=recv,
                    attr=method,
                    ctx=ast.Load(),
                ),
                args=args,
                keywords=[],
            )
        # Nothing claimed this name: this is the point where it would become a
        # host attribute call, so a near-miss on a typed container is refused
        # here rather than after the run-time `AttributeError`.
        self._check_method_exists(e)
        attr = ast.Attribute(value=recv, attr=e.method, ctx=ast.Load())
        args = [self.translate_expr(a) for a in e.args]
        return ast.Call(func=attr, args=args, keywords=[])

    _STMT_KEYWORDS: ClassVar[dict[str, str]] = {
        "Return": "return",
        "Break": "break",
        "Continue": "continue",
        "While": "while",
        "For": "for",
        "Loop": "loop",
        "LetStmt": "let",
        "Assign": "assignment",
        "CompoundAssign": "assignment",
        "ExprStmt": "expression",
        "IfExpr": "if",
        "MatchExpr": "match",
    }

    def _stmt_keyword(self, stmt: object) -> str:
        """Name a statement the way the source would spell it."""
        if type(stmt).__name__ == "ExprStmt":
            # `return x;` inside a block arrives wrapped: the statement is an
            # expression statement whose expression is the `return`, and the
            # reader needs the inner keyword, not "expression".
            inner = getattr(stmt, "expr", None)
            if inner is not None and type(inner).__name__ in self._STMT_KEYWORDS:
                return self._STMT_KEYWORDS[type(inner).__name__]
        return self._STMT_KEYWORDS.get(type(stmt).__name__, type(stmt).__name__.lower())

    def _translate_block_expr(
        self, block: Block, context: str = "block expression"
    ) -> ast.expr:
        """Translate ``{ stmt* tail? }`` used in expression position.

        Python has no block expressions, so statement results are chained with
        the walrus operator inside a tuple, and the final element yields the
        block's tail value. ``context`` names the construct in the refusal, so
        a `return` inside `try { ... }` says which block it cannot leave.
        """
        if not block.stmts:
            if block.tail is None:
                return ast.Constant(value=None)
            return self.translate_expr(block.tail)

        previous_binding_types = self._binding_types
        previous_map_value_types = self._map_value_types
        previous_slot_bindings = self._slot_bindings
        previous_numeric_types = self._numeric_types
        previous_immutable_bindings = self._immutable_bindings
        self._binding_types = dict(previous_binding_types)
        self._map_value_types = dict(previous_map_value_types)
        self._slot_bindings = set(previous_slot_bindings)
        self._numeric_types = dict(previous_numeric_types)
        self._immutable_bindings = set(previous_immutable_bindings)
        try:
            values: list[ast.expr] = []
            for stmt in block.stmts:
                translated = self.translate_stmt(stmt)
                if len(translated) != 1:
                    raise TranslateError(
                        f"`{self._stmt_keyword(stmt)}` cannot appear in a "
                        f"{context}: the block has to produce one value, and "
                        "that statement produces none",
                        stmt.line,
                        stmt.col,
                    )
                node = translated[0]
                if (
                    isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                ):
                    values.append(
                        ast.NamedExpr(
                            target=node.targets[0],
                            value=node.value,
                        )
                    )
                elif isinstance(node, ast.AnnAssign) and isinstance(
                    node.target, ast.Name
                ):
                    values.append(
                        ast.NamedExpr(
                            target=ast.Name(id=node.target.id, ctx=ast.Store()),
                            value=node.value or ast.Constant(value=None),
                        )
                    )
                elif isinstance(node, ast.Expr):
                    values.append(node.value)
                else:
                    raise TranslateError(
                        f"`{self._stmt_keyword(stmt)}` cannot appear in a "
                        f"{context}: only `let`, assignment and expression "
                        "statements carry a value here",
                        stmt.line,
                        stmt.col,
                    )
            if block.tail is not None:
                values.append(self.translate_expr(block.tail))
            else:
                values.append(ast.Constant(value=None))
        finally:
            self._binding_types = previous_binding_types
            self._map_value_types = previous_map_value_types
            self._slot_bindings = previous_slot_bindings
            self._numeric_types = previous_numeric_types
            self._immutable_bindings = previous_immutable_bindings
        if len(values) == 1:
            return values[0]
        return ast.Subscript(
            value=ast.Tuple(elts=values, ctx=ast.Load()),
            slice=ast.Constant(value=-1),
            ctx=ast.Load(),
        )

    def _translate_type_assertion(self, e: Call) -> ast.expr:
        """`assert_type::<T>(expr)`: check the inferred type, then produce `None`.

        The check is compile-time and the node becomes a constant, so the
        assertion has no runtime cost and no runtime effect.
        """
        func = e.func
        assert isinstance(func, Path)
        if len(func.generic_args) != 1 or len(e.args) != 1:
            raise TypeAssertionError(
                "assert_type takes one type argument and one expression",
                "assert_type::<T>(expr)",
                e.line,
                e.col,
                getattr(e, "span", None),
            )
        expected = func.generic_args[0]
        expected_name = self._type_name_of(expected)
        found = self._known_expr_type(e.args[0])
        if found is None:
            raise TypeAssertionError(
                "unknown (the type checker could not infer this expression)",
                expected_name or "?",
                e.line,
                e.col,
                getattr(e, "span", None),
            )
        if found != expected_name:
            raise TypeAssertionError(
                found,
                expected_name or "?",
                e.line,
                e.col,
                getattr(e, "span", None),
            )
        return ast.Constant(value=None)

    def _translate_async_yield_from(self, e: Expr) -> list[ast.stmt]:
        """Lower `yield from inner` inside an async fn to an explicit driver.

        CPython forbids `yield from` in an `async def`, and `async for` would
        drop `asend` values. The generated loop calls `__anext__` for a plain
        resume and `asend` for a sent value, then yields that value outward,
        so an outer `asend` reaches the inner async generator unchanged.
        """
        suffix = f"{e.line}_{getattr(e, 'col', 0)}"
        inner = ast.Name(id=f"_pg_yf_inner_{suffix}", ctx=ast.Store())
        iterator = ast.Name(id=f"_pg_yf_iter_{suffix}", ctx=ast.Store())
        sent = ast.Name(id=f"_pg_yf_sent_{suffix}", ctx=ast.Store())
        value = ast.Name(id=f"_pg_yf_value_{suffix}", ctx=ast.Store())
        inner_load = ast.Name(id=inner.id, ctx=ast.Load())
        iterator_load = ast.Name(id=iterator.id, ctx=ast.Load())
        sent_load = ast.Name(id=sent.id, ctx=ast.Load())
        value_load = ast.Name(id=value.id, ctx=ast.Load())
        call_anext = ast.Call(
            func=ast.Attribute(value=iterator_load, attr="__anext__", ctx=ast.Load()),
            args=[],
            keywords=[],
        )
        call_asend = ast.Call(
            func=ast.Attribute(value=iterator_load, attr="asend", ctx=ast.Load()),
            args=[sent_load],
            keywords=[],
        )
        step = ast.If(
            test=ast.Compare(
                left=sent_load,
                ops=[ast.Is()],
                comparators=[ast.Constant(value=None)],
            ),
            body=[ast.Assign(targets=[value], value=ast.Await(value=call_anext))],
            orelse=[ast.Assign(targets=[value], value=ast.Await(value=call_asend))],
        )
        loop = ast.While(
            test=ast.Constant(value=True),
            body=[
                ast.Try(
                    body=[step],
                    handlers=[
                        ast.ExceptHandler(
                            type=ast.Name(id="StopAsyncIteration", ctx=ast.Load()),
                            name=None,
                            body=[ast.Break()],
                        )
                    ],
                    orelse=[],
                    finalbody=[],
                ),
                ast.Assign(targets=[sent], value=ast.Yield(value=value_load)),
            ],
            orelse=[],
        )
        return [
            ast.Assign(targets=[inner], value=self.translate_expr(e.value)),
            ast.Assign(
                targets=[iterator],
                value=ast.Call(
                    func=ast.Attribute(
                        value=inner_load, attr="__aiter__", ctx=ast.Load()
                    ),
                    args=[],
                    keywords=[],
                ),
            ),
            ast.Assign(targets=[sent], value=ast.Constant(value=None)),
            loop,
        ]

    _PRINT_BUILTINS: ClassVar[dict[str, tuple[bool, bool, bool, bool]]] = {
        "print": (False, False, False, False),
        "println": (False, False, False, False),
        "eprint": (False, True, False, False),
        "eprintln": (False, True, False, False),
        "print_debug": (False, False, True, False),
        "try_print": (False, False, False, True),
        "try_eprint": (False, True, False, True),
    }

    def _translate_print_builtin(self, call: Call) -> ast.expr:
        """Lower `print(...)` and friends, including `sep`/`end` keywords."""
        assert isinstance(call.func, Ident)
        _newline, stderr, debug, fallible = self._PRINT_BUILTINS[call.func.name]
        values: list[ast.expr] = []
        sep = " "
        end = "\n"
        named_seen = False
        names = list(call.arg_names) + [None] * (len(call.args) - len(call.arg_names))
        for index, (name, arg) in enumerate(zip(names, call.args)):
            if name is None:
                if named_seen:
                    raise TranslateError(
                        f"`{call.func.name}` takes positional values before "
                        "`sep` and `end`",
                        arg.line,
                        arg.col,
                        getattr(arg, "span", None),
                    )
                values.append(self.translate_expr(arg))
                continue
            named_seen = True
            if name not in {"sep", "end"}:
                raise TranslateError(
                    f"`{call.func.name}` does not take a `{name}` argument; "
                    "only `sep` and `end` are available",
                    arg.line,
                    arg.col,
                    getattr(arg, "span", None),
                )
            if not isinstance(arg, LitStr):
                raise TranslateError(
                    f"`{name}` must be a string literal so both lanes can "
                    "build the same output",
                    arg.line,
                    arg.col,
                    getattr(arg, "span", None),
                )
            if name == "sep":
                sep = arg.value
            else:
                end = arg.value
        if getattr(call, "inline_format", False) and values:
            rendered = ast.Call(
                func=ast.Name(id="_builtin_format", ctx=ast.Load()),
                args=[
                    ast.Constant(value=call.args[0].value),
                    ast.List(elts=values[1:], ctx=ast.Load()),
                ],
                keywords=[],
            )
            values = [rendered]
        return ast.Call(
            func=ast.Name(id="_builtin_print", ctx=ast.Load()),
            args=[
                ast.List(elts=values, ctx=ast.Load()),
                ast.Constant(value=sep),
                ast.Constant(value=end),
                ast.Constant(value=debug),
                ast.Constant(value=stderr),
                ast.Constant(value=fallible),
            ],
            keywords=[],
        )

    def translate_expr(self, e: Expr) -> ast.expr:
        if isinstance(e, Yield):
            return ast.Yield(
                value=(self.translate_expr(e.value) if e.value is not None else None)
            )
        if isinstance(e, YieldFrom):
            if self._async_fn_depth:
                raise TranslateError(
                    "`yield from` inside an `async fn` is only supported as a "
                    "statement; bind each forwarded value explicitly",
                    e.line,
                    getattr(e, "col", 0),
                )
            return ast.YieldFrom(value=self.translate_expr(e.value))
        if isinstance(e, LitInt):
            return ast.Constant(value=e.value)
        if isinstance(e, LitFloat):
            return ast.Constant(value=e.value)
        if isinstance(e, LitStr):
            return ast.Constant(value=e.value)
        if isinstance(e, LitChar):
            return ast.Constant(value=e.value)
        if isinstance(e, LitBool):
            return ast.Constant(value=e.value)
        if isinstance(e, OptChain):
            # R1-1: `a?.f` / `a?.m(..)` / `a?[i]` becomes one helper call so the
            # short circuit lives in one place for every backend that supports it.
            # The subject must be an `Option` (E014), and a field step names a
            # member the payload must carry: a misspelled one is E003 at check
            # time, never a `None` that hides the typo.
            self._check_chain_subject(e)
            self._check_chain_fields(e)
            steps: list[ast.expr] = []
            current = self._chain_subject_struct(e.base)
            for kind, key in e.steps:
                if kind == "field":
                    steps.append(
                        ast.Tuple(
                            elts=[ast.Constant(value="field"), ast.Constant(value=key)],
                            ctx=ast.Load(),
                        )
                    )
                    current = self.struct_field_types.get(current or "", {}).get(
                        str(key)
                    )
                elif kind == "call":
                    name, call_args = key
                    helper = (
                        self._extend_helpers.get((current, name))
                        if current is not None
                        else None
                    )
                    translated = [self.translate_expr(arg) for arg in call_args]
                    if helper is not None:
                        # An `#[extend]` method is a module-level function, not
                        # an attribute on the value, so `o?.moved()` cannot use
                        # the ordinary `getattr` path. Carry the helper itself
                        # in the step and let the chain call it with the payload
                        # as the receiver.
                        steps.append(
                            ast.Tuple(
                                elts=[
                                    ast.Constant(value="static"),
                                    ast.Name(id=helper, ctx=ast.Load()),
                                    ast.List(elts=translated, ctx=ast.Load()),
                                ],
                                ctx=ast.Load(),
                            )
                        )
                    else:
                        steps.append(
                            ast.Tuple(
                                elts=[
                                    ast.Constant(value="call"),
                                    ast.Tuple(
                                        elts=[
                                            ast.Constant(value=name),
                                            ast.List(elts=translated, ctx=ast.Load()),
                                        ],
                                        ctx=ast.Load(),
                                    ),
                                ],
                                ctx=ast.Load(),
                            )
                        )
                    current = self._method_return_types.get((current or "", name))
                else:
                    steps.append(
                        ast.Tuple(
                            elts=[
                                ast.Constant(value="index"),
                                self.translate_expr(key),
                            ],
                            ctx=ast.Load(),
                        )
                    )
                    current = None
            return ast.Call(
                func=ast.Name(id="_opt_chain", ctx=ast.Load()),
                args=[
                    self.translate_expr(e.base),
                    ast.List(elts=steps, ctx=ast.Load()),
                    # The position rides along so a step that names a member the
                    # value does not carry points at the chain, not at run time.
                    ast.Constant(value=e.line),
                    ast.Constant(value=e.col),
                ],
                keywords=[],
            )
        if isinstance(e, StructUpdate):
            # R1-3: `base with { f: v }` copies the struct and overwrites fields.
            base = e.base
            from backends.errors import UpdateExtensionError

            if isinstance(base, OptChain):
                raise UpdateExtensionError(
                    "`with` needs a struct, but an optional chain answers "
                    "`Option`: unwrap it first",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            base_type = self._expr_struct_type(base)
            if base_type is None:
                base_type = self._known_expr_type(base)
            known: set[str] | None = None
            struct_type = base_type
            if base_type is not None:
                struct_type = base_type.split(":", 1)[0]
                known = self.struct_fields.get(struct_type)
                if known is None:
                    # A scalar, a collection, an `Option` or a host type has no
                    # fields to replace, and the emit path would have read one
                    # off the value at run time (`list has no field ...`).
                    raise UpdateExtensionError(
                        f"`with` needs a struct, but `{struct_type}` is not one",
                        e.line,
                        e.col,
                        getattr(e, "span", None),
                    )
            if known is not None:
                for field_name, _value in e.fields:
                    if field_name not in known:
                        raise UpdateExtensionError(
                            f"`with` names unknown field `{field_name}` on {struct_type}",
                            e.line,
                            e.col,
                            getattr(e, "span", None),
                        )
            return ast.Call(
                func=ast.Name(id="_struct_with", ctx=ast.Load()),
                args=[
                    self.translate_expr(base),
                    ast.Dict(
                        keys=[ast.Constant(value=name) for name, _v in e.fields],
                        values=[self.translate_expr(value) for _n, value in e.fields],
                    ),
                ],
                keywords=[],
            )
        if isinstance(e, MethodRef):
            # R1-2: `&.name` is a closure that calls `name` on its receiver.
            receiver = ast.arg(arg="_method_ref_receiver", annotation=None)
            return ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[receiver],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[],
                    vararg=None,
                    kwarg=None,
                ),
                body=ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_method_ref_receiver", ctx=ast.Load()),
                        attr=e.name,
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                ),
            )
        if isinstance(e, Ident):
            slot = self._static_slots.get(e.name)
            if slot is not None:
                return ast.Attribute(
                    value=ast.Name(id=slot, ctx=ast.Load()),
                    attr="value",
                    ctx=ast.Load(),
                )
            self._check_known_ident(e)
            if e.name in self._cell_bindings:
                return ast.Call(
                    func=ast.Name(id="_cell_read", ctx=ast.Load()),
                    args=[ast.Name(id=e.name, ctx=ast.Load())],
                    keywords=[],
                )
            return ast.Name(id=e.name, ctx=ast.Load())
        if isinstance(e, Path):
            if e.segments == ["PhantomData"]:
                inner = (
                    self._binding_type_name(e.generic_args[0])
                    if e.generic_args
                    else None
                )
                return ast.Call(
                    func=ast.Name(id="_phantom_data", ctx=ast.Load()),
                    args=[ast.Constant(value=inner or "_")],
                    keywords=[],
                )
            if (
                len(e.segments) == 2
                and e.segments[0] == "Ordering"
                and e.segments[1]
                in {"Relaxed", "Acquire", "Release", "AcqRel", "SeqCst"}
            ):
                return ast.Attribute(
                    value=ast.Name(id="_Ordering", ctx=ast.Load()),
                    attr=e.segments[1],
                    ctx=ast.Load(),
                )
            if e.segments == ["Option", "None"]:
                return ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_Option", ctx=ast.Load()),
                        attr="none",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                )
            if (
                len(e.segments) == 2
                and e.segments[0] in {"f64", "f32"}
                and e.segments[1]
                in {
                    "INFINITY",
                    "NEG_INFINITY",
                    "NAN",
                    "EPSILON",
                    "MAX",
                    "MIN",
                    "PI",
                    "E",
                    "TAU",
                    "SQRT2",
                    "SQRT1_2",
                    "LN2",
                    "LN10",
                    "LOG2E",
                    "LOG10E",
                }
            ):
                # The value is known at translation time, so it becomes a
                # literal; nothing about infinity needs a runtime object.
                import sys

                values = {
                    "INFINITY": float("inf"),
                    "NEG_INFINITY": float("-inf"),
                    "NAN": float("nan"),
                    "EPSILON": sys.float_info.epsilon,
                    "MAX": sys.float_info.max,
                    "MIN": sys.float_info.min,
                    "PI": math.pi,
                    "E": math.e,
                    "TAU": math.tau,
                    "SQRT2": math.sqrt(2.0),
                    "SQRT1_2": math.sqrt(0.5),
                    "LN2": math.log(2.0),
                    "LN10": math.log(10.0),
                    "LOG2E": 1.0 / math.log(2.0),
                    "LOG10E": 1.0 / math.log(10.0),
                }
                return ast.Constant(value=values[e.segments[1]])
            # A::B::C -> if A is a known struct/enum, emit A.B (or A.B.C)
            if len(e.segments) >= 2:
                first = e.segments[0]
                if first in self.struct_names or first in self.enum_names:
                    node: ast.expr = ast.Name(id=first, ctx=ast.Load())
                    for seg in e.segments[1:]:
                        node = ast.Attribute(
                            value=node,
                            attr=self._python_identifier(seg),
                            ctx=ast.Load(),
                        )
                    return node
            return ast.Name(
                id=self._python_identifier(e.segments[-1]),
                ctx=ast.Load(),
            )
        if isinstance(e, OptionSome):
            return ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="_Option", ctx=ast.Load()),
                    attr="some",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.value)],
                keywords=[],
            )
        if isinstance(e, OptionNone):
            return ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="_Option", ctx=ast.Load()),
                    attr="none",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if isinstance(e, ResultOk):
            return ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="_Result", ctx=ast.Load()),
                    attr="from_ok",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.value)],
                keywords=[],
            )
        if isinstance(e, ResultErr):
            return ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="_Result", ctx=ast.Load()),
                    attr="from_err",
                    ctx=ast.Load(),
                ),
                args=[self.translate_expr(e.value)],
                keywords=[],
            )

        if isinstance(e, Paren):
            return self.translate_expr(e.inner)
        if isinstance(e, Unary):
            if (
                e.op == "-"
                and isinstance(e.operand, Cast)
                and isinstance(e.operand.ty, TypeName)
                and e.operand.ty.name in {"isize", "usize"}
            ):
                return self.translate_cast(
                    Cast(
                        e.operand.line,
                        e.operand.col,
                        Unary(
                            e.line,
                            e.col,
                            "-",
                            e.operand.expr,
                        ),
                        e.operand.ty,
                    )
                )
            return self._translate_unary(e)
        if isinstance(e, Binary):
            return self._translate_binary(e)
        if isinstance(e, (Assign, CompoundAssign)):
            raise TranslateError(
                "Assign cannot appear in expression position",
                e.line,
                e.col,
            )
        if isinstance(e, Call):
            if isinstance(e.func, Ident) and e.func.name in self._const_fn_bodies:
                folded = self._fold_const_call(e)
                if folded is not None:
                    return folded
            if (
                isinstance(e.func, Ident)
                and e.func.name in {"int", "float"}
                and len(e.args) == 1
                and self._known_expr_type(e.args[0]) is None
            ):
                # The checker refuses a container, a struct, an enum, or unit,
                # but a value it could not type still reaches CPython's `int()`,
                # which answers a bare `TypeError` with no position - that is
                # how the fuzzer saw the reference diverge from a lane that
                # carried the wrapper through. The call site is the last place
                # the position is known, so the conversion goes through a guard.
                return ast.Call(
                    func=ast.Name(id="_runtime_convert", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.args[0]),
                        ast.Constant(value=e.func.name),
                        ast.Constant(value=e.line),
                        ast.Constant(value=e.col),
                    ],
                    keywords=[],
                )
            if isinstance(e.func, Ident) and e.func.name in self._PRINT_BUILTINS:
                return self._translate_print_builtin(e)
            if isinstance(e.func, Ident) and e.func.name in self.foreign_fns:
                # A foreign declaration carries a signature but no body. The
                # call is checked here, at the one place its shape is known,
                # and then refused at run time: python has no linker.
                declared = self.foreign_fns[e.func.name]
                if len(e.args) != len(declared):
                    raise TranslateError(
                        f"`{e.func.name}` is a foreign declaration and takes "
                        f"{len(declared)} argument(s), but {len(e.args)} were given",
                        e.line,
                        e.col,
                    )
                return ast.Call(
                    func=ast.Name(id=e.func.name, ctx=ast.Load()),
                    args=[self.translate_expr(a) for a in e.args],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and len(e.func.segments) == 2
                and e.func.segments[0] in {"Vector", "Mask"}
            ):
                lane = self._lane_call(e)
                if lane is not None:
                    return lane
            if isinstance(e.func, Path) and e.func.segments == [
                "thread",
                "spawn",
            ]:
                if len(e.args) != 1 or not isinstance(e.args[0], Closure):
                    raise TranslateError(
                        "`thread::spawn` takes one || closure", e.line, e.col
                    )
                if e.args[0].params:
                    raise TranslateError(
                        "the spawn closure takes no parameters", e.line, e.col
                    )
                return ast.Call(
                    func=ast.Name(id="_thread_spawn", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments == [
                "Barrier",
                "new",
            ]:
                if len(e.args) != 1:
                    raise TranslateError(
                        "`Barrier::new` takes one argument", e.line, e.col
                    )
                return ast.Call(
                    func=ast.Name(id="_barrier_new", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments in (
                ["ptr", "alloc"],
                ["ptr", "read"],
                ["ptr", "write"],
                ["ptr", "free"],
            ):
                name = e.func.segments[1]
                expected = 2 if name == "write" else 1
                if len(e.args) != expected:
                    raise TranslateError(
                        f"`ptr::{name}` takes {expected} argument(s)",
                        e.line,
                        e.col,
                    )
                return ast.Call(
                    func=ast.Name(id=f"_ptr_{name}", ctx=ast.Load()),
                    args=[self.translate_expr(a) for a in e.args],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments == ["mpsc", "channel"]:
                if e.args:
                    raise TranslateError(
                        "`mpsc::channel` takes no arguments", e.line, e.col
                    )
                return ast.Call(
                    func=ast.Name(id="_channel_new", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments == [
                "MaybeUninit",
                "uninit",
            ]:
                if e.args:
                    raise TranslateError(
                        "`MaybeUninit::uninit` takes no arguments", e.line, e.col
                    )
                return ast.Call(
                    func=ast.Name(id="_maybe_uninit_new", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments in (
                ["Rc", "new"],
                ["Arc", "new"],
                ["Rc", "strong_count"],
                ["Arc", "strong_count"],
                ["Rc", "clone"],
                ["Arc", "clone"],
                ["Cell", "new"],
                ["RefCell", "new"],
                ["UnsafeCell", "new"],
                ["ManuallyDrop", "new"],
                ["Mutex", "new"],
                ["RwLock", "new"],
                ["Pin", "new"],
                ["Condvar", "new"],
                ["MaybeUninit", "new"],
                *[
                    [name, "new"]
                    for name in (
                        "AtomicBool",
                        "AtomicI32",
                        "AtomicI64",
                        "AtomicU32",
                        "AtomicU64",
                        "AtomicUsize",
                    )
                ],
            ):
                segment = e.func.segments[1]
                if segment == "new" and e.func.segments[0] in (
                    "RefCell",
                    "UnsafeCell",
                    "ManuallyDrop",
                ):
                    if len(e.args) != 1:
                        raise TranslateError(
                            f"`{e.func.segments[0]}::new` takes one argument",
                            e.line,
                            e.col,
                        )
                    if e.func.segments[0].startswith("Atomic"):
                        return ast.Call(
                            func=ast.Name(id="_atomic_new", ctx=ast.Load()),
                            args=[self.translate_expr(e.args[0])],
                            keywords=[],
                        )
                    helper = {
                        "RefCell": "_refcell_new",
                        "UnsafeCell": "_unsafecell_new",
                        "ManuallyDrop": "_manual_new",
                    }[e.func.segments[0]]
                    return ast.Call(
                        func=ast.Name(id=helper, ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0] == "MaybeUninit":
                    if len(e.args) != 1:
                        raise TranslateError(
                            "`MaybeUninit::new` takes one argument", e.line, e.col
                        )
                    return ast.Call(
                        func=ast.Name(id="_maybe_uninit_new", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0] == "Condvar":
                    if e.args:
                        raise TranslateError(
                            "`Condvar::new` takes no arguments", e.line, e.col
                        )
                    return ast.Call(
                        func=ast.Name(id="_condvar_new", ctx=ast.Load()),
                        args=[],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0] == "Pin":
                    if len(e.args) != 1:
                        raise TranslateError(
                            "`Pin::new` takes one argument", e.line, e.col
                        )
                    return ast.Call(
                        func=ast.Name(id="_pin_new", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0] in {"Mutex", "RwLock"}:
                    if len(e.args) != 1:
                        raise TranslateError(
                            f"`{e.func.segments[0]}::new` takes one argument",
                            e.line,
                            e.col,
                        )
                    helper = (
                        "_mutex_new" if e.func.segments[0] == "Mutex" else "_rwlock_new"
                    )
                    return ast.Call(
                        func=ast.Name(id=helper, ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0].startswith("Atomic"):
                    if len(e.args) != 1:
                        raise TranslateError(
                            f"`{e.func.segments[0]}::new` takes one argument",
                            e.line,
                            e.col,
                        )
                    return ast.Call(
                        func=ast.Name(id="_atomic_new", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "clone" and len(e.args) == 1:
                    # `Rc::clone(&a)` is the associated-function spelling of
                    # `a.clone()`; both must raise the count once.
                    return ast.Call(
                        func=ast.Name(id="_clone", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and e.func.segments[0] == "Cell":
                    if len(e.args) != 1:
                        raise TranslateError(
                            "`Cell::new` takes one argument", e.line, e.col
                        )
                    return ast.Call(
                        func=ast.Name(id="_cell_new", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "new" and len(e.args) == 1:
                    return ast.Call(
                        func=ast.Name(id="_strong_new", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                if segment == "strong_count" and len(e.args) == 1:
                    return ast.Call(
                        func=ast.Name(id="_strong_count", ctx=ast.Load()),
                        args=[self.translate_expr(e.args[0])],
                        keywords=[],
                    )
                raise TranslateError(
                    f"`{e.func.segments[0]}::{segment}` takes one argument",
                    e.line,
                    e.col,
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments in (["mem", "forget"], ["std", "mem", "forget"])
                and len(e.args) == 1
            ):
                # `mem::forget(x)` ends the value's life without running its
                # destructor. On Python that means marking it dropped so the
                # frame-exit `__del__` stays quiet, and running nothing else.
                return ast.Call(
                    func=ast.Name(id="_mem_forget", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["Box", "new"]
                and len(e.args) != 1
            ):
                raise TranslateError(
                    "`Box::new` takes exactly one argument",
                    e.line,
                    e.col,
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["Option", "Some"]
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_Option", ctx=ast.Load()),
                        attr="some",
                        ctx=ast.Load(),
                    ),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if isinstance(e.func, Path) and e.func.segments == ["Option", "None"]:
                return ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id="_Option", ctx=ast.Load()),
                        attr="none",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                )
            if self._box_new_value(e) is not None:
                # `Box<T>` is a pointer: in a Python backend the boxed value is
                # the value. A `Box<dyn Trait>` annotation wraps it further,
                # see `_dyn_trait_name` (SPEC 10.139).
                return self.translate_expr(self._box_new_value(e))
            if isinstance(e.func, Ident) and e.func.name == "assert_type":
                raise TypeAssertionError(
                    "assert_type needs a type argument",
                    "assert_type::<T>(expr)",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments[-1:] == ["assert_type"]
                and e.func.generic_args
            ):
                return self._translate_type_assertion(e)
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["String", "from"]
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Name(id="str", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["String", "new"]
                and not e.args
            ):
                # `String` lowers to a Python `str`, and `str` has no `new()`,
                # so without this branch `String::new()` reached the generic
                # path as a bare `new()` and failed at run time with a
                # NameError instead of a diagnostic.
                return ast.Constant(value="")
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["Vec", "new"]
                and not e.args
            ):
                # `Vec<T>` lowers to a Python list; without this branch the
                # call reached the generic path as a bare `new()`, which no
                # module defines, and `Vec::new()` failed at run time.
                return ast.List(elts=[], ctx=ast.Load())
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["Vec", "with_capacity"]
                and len(e.args) == 1
            ):
                return ast.List(elts=[], ctx=ast.Load())
            if (
                isinstance(e.func, Path)
                and e.func.segments in (["ArrayBuffer", "new"], ["Buffer", "new"])
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Name(id="ArrayBuffer", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["DataView", "new"]
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Name(id="DataView", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and len(e.func.segments) == 2
                and e.func.segments[0]
                in {
                    "Error",
                    "TypeError",
                    "RangeError",
                    "SyntaxError",
                    "ReferenceError",
                    "EvalError",
                    "URIError",
                }
                and e.func.segments[1] == "new"
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Name(id="Error", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.args[0]),
                        ast.Constant(value=e.func.segments[0]),
                    ],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and len(e.func.segments) == 2
                and e.func.segments[0] in {"json", "JSON"}
                and e.func.segments[1] in {"parse", "stringify"}
                and len(e.args) == 1
            ):
                helper = (
                    "_json_parse" if e.func.segments[1] == "parse" else "_json_encode"
                )
                return ast.Call(
                    func=ast.Name(id=helper, ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments in (["VecDeque", "new"],)
                and not e.args
            ):
                # A deque is the runtime `_VecDeque`: `push_front`, `pop_front`
                # and `front` exist on the class, so the generic method path
                # reaches them by name.
                return ast.Call(
                    func=ast.Name(id="_VecDeque", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["OnceLock", "new"]
                and not e.args
            ):
                # A fresh lock starts uninitialised; `get_or_init` fills it.
                return ast.Call(
                    func=ast.Name(id="_OnceLock", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["BinaryHeap", "new"]
                and not e.args
            ):
                return ast.Call(
                    func=ast.Name(id="_BinaryHeap", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments in (["LinkedList", "new"], ["BitSet", "new"])
                and not e.args
            ):
                # Both containers start empty; the class carries the methods,
                # so the generic method path reaches them by name.
                runtime = (
                    "_LinkedList" if e.func.segments[0] == "LinkedList" else "_BitSet"
                )
                return ast.Call(
                    func=ast.Name(id=runtime, ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["FrozenSet", "new"]
                and not e.args
            ):
                return ast.Call(
                    func=ast.Name(id="_FrozenSet", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["FrozenSet", "from_vec"]
                and len(e.args) == 1
            ):
                return ast.Call(
                    func=ast.Name(id="_FrozenSet", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["VecDeque", "with_capacity"]
                and len(e.args) == 1
            ):
                # A queue has no capacity to honour in Python; the argument is
                # evaluated and the queue starts empty.
                return ast.Call(
                    func=ast.Name(id="_VecDeque", ctx=ast.Load()),
                    args=[ast.List(elts=[], ctx=ast.Load())],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["HashMap", "new"]
                and not e.args
            ):
                return ast.Dict(keys=[], values=[])
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["HashSet", "new"]
                and not e.args
            ):
                return ast.Call(
                    func=ast.Name(id="_hashset_new", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if len(e.args) == 1 and (
                isinstance(e.func, Ident) and e.func.name == "sleep_ms"
            ):
                return ast.Call(
                    func=ast.Name(id="_sleep_ms", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                len(e.args) == 2
                and isinstance(e.func, Ident)
                and e.func.name == "timeout"
            ):
                return ast.Call(
                    func=ast.Name(id="_timeout", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.args[0]),
                        self.translate_expr(e.args[1]),
                    ],
                    keywords=[],
                )
            if len(e.args) == 1 and (
                isinstance(e.func, Ident) and e.func.name == "spawn"
            ):
                return ast.Call(
                    func=ast.Name(id="_spawn", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if not e.args and (
                (isinstance(e.func, Ident) and e.func.name == "yield_now")
                or (
                    isinstance(e.func, Path)
                    and e.func.segments[-1:] == ["yield_now"]
                    and e.func.segments[0] in ("yield_now", "task", "std")
                )
            ):
                return ast.Call(
                    func=ast.Name(id="_yield_now", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if len(e.args) == 1 and (
                (isinstance(e.func, Ident) and e.func.name == "block_on")
                or (
                    isinstance(e.func, Path)
                    and e.func.segments[-1:] == ["block_on"]
                    and e.func.segments[0] in ("block_on", "future", "std")
                )
            ):
                return ast.Call(
                    func=ast.Name(id="_block_on", ctx=ast.Load()),
                    args=[self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["BTreeSet", "new"]
                and not e.args
            ):
                return ast.Call(
                    func=ast.Name(id="_hashset_new", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            if (
                isinstance(e.func, Path)
                and e.func.segments == ["BTreeMap", "new"]
                and not e.args
            ):
                return ast.Call(
                    func=ast.Name(id="_btreemap_new", ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            self._check_call_arguments(e)
            if isinstance(e.func, Ident) and e.func.name == "panic":
                args = [self.translate_expr(a) for a in e.args]
                # The position travels with the call, so the five-line block
                # can report the line the panic came from.
                return ast.Call(
                    func=ast.Name(id="_panic", ctx=ast.Load()),
                    args=args,
                    keywords=[
                        ast.keyword(arg="line", value=ast.Constant(value=e.line)),
                        ast.keyword(arg="col", value=ast.Constant(value=e.col)),
                    ],
                )
            if isinstance(e.func, Ident) and e.func.name == "catch_unwind":
                if len(e.args) != 1 or not isinstance(e.args[0], Closure):
                    raise TranslateError(
                        "catch_unwind takes one || closure with no parameters",
                        e.line,
                        e.col,
                    )
                if e.args[0].params:
                    raise TranslateError(
                        "the catch_unwind closure takes no parameters",
                        e.line,
                        e.col,
                    )
                return ast.Call(
                    func=ast.Name(id="_catch_unwind", ctx=ast.Load()),
                    args=[self._translate_closure(e.args[0])],
                    keywords=[],
                )
            pyo3_error = self._pyo3_new_err(e)
            if pyo3_error is not None:
                return pyo3_error
            # A call's callee is judged by `_require_resolvable_callee`, whose
            # message names the macro form; the bare-identifier check must not
            # pre-empt it.
            self._skip_ident_check = True
            try:
                func = self.translate_expr(e.func)
            finally:
                self._skip_ident_check = False
            self._require_resolvable_callee(func, e)
            callee_name = self._direct_callee_name(e.func)
            if callee_name is not None and callee_name in _FS_HELPERS:
                # A seam is reached by name, never by identifier: inside a class
                # body Python would mangle it.
                func = _host_lookup(callee_name)
            call_args = (
                self._order_call_arguments(e, callee_name)
                if callee_name and callee_name in self._function_param_names
                else e.args
            )
            args = [self.translate_expr(a) for a in call_args]
            if isinstance(e.func, Path) and len(e.func.segments) == 2:
                payload_types = self.enum_variant_fields.get(
                    e.func.segments[0], {}
                ).get(e.func.segments[1])
                if payload_types:
                    args = [
                        self._lower_to_type(
                            a,
                            payload_types[index]
                            if index < len(payload_types)
                            else None,
                        )
                        for index, a in enumerate(e.args)
                    ]
                    return ast.Call(func=func, args=args, keywords=[])
            callee = self._direct_callee_name(e.func)
            param_types = self._function_param_types.get(callee) if callee else None
            if param_types:
                for index, expected in enumerate(param_types):
                    if expected is None or index >= len(args):
                        continue
                    args[index] = self._lower_to_type(call_args[index], expected)
                    if (
                        isinstance(expected, TypeName)
                        and expected.name in self._drop_struct_types
                    ):
                        args[index] = ast.Call(
                            func=ast.Name(id="_polyglot_move", ctx=ast.Load()),
                            args=[args[index]],
                            keywords=[],
                        )
            return ast.Call(func=func, args=args, keywords=[])
        if isinstance(e, MethodCall):
            e = self._autoderef_receiver(e)
            self._check_usize_method_args(e)
            # `a?.b.len()` reaches the wrapper: name the two ways out instead
            # of letting the run time answer `object of type '_Option' has no len()`.
            self._check_chain_result_member(e.receiver, e.method, e)
            recv = self.translate_expr(e.receiver)
            if e.method == "into_iter" and not e.args:
                return recv
            if (
                e.method == "resume"
                and not e.args
                and self._is_iterator_expr(e.receiver)
            ):
                return ast.Call(
                    func=ast.Name(id="_gen_resume", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if (
                e.method == "send"
                and len(e.args) == 1
                and self._is_iterator_expr(e.receiver)
            ):
                return ast.Call(
                    func=ast.Name(id="_gen_send", ctx=ast.Load()),
                    args=[recv, self.translate_expr(e.args[0])],
                    keywords=[],
                )
            if e.method == "next" and not e.args and self._is_iterator_expr(e.receiver):
                return ast.Call(
                    func=ast.Name(id="_iter_next", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if e.method == "iter" and not e.args and self._is_vec_expr(e.receiver):
                return ast.Call(
                    func=ast.Name(id="iter", ctx=ast.Load()),
                    args=[recv],
                    keywords=[],
                )
            if (
                e.method == "or_default"
                and not e.args
                and self._is_map_entry_expr(e.receiver)
            ):
                value_type = self._map_value_type_for_entry(e.receiver)
                return ast.Call(
                    func=ast.Attribute(value=recv, attr="or_default", ctx=ast.Load()),
                    args=[ast.Constant(value=value_type)],
                    keywords=[],
                )
            if e.method == "downcast" and len(e.generic_args) == 1 and not e.args:
                return ast.Call(
                    func=ast.Name(id="_dyn_downcast", ctx=ast.Load()),
                    args=[recv, self.translate_type(e.generic_args[0])],
                    keywords=[],
                )
            extend_helper = self._extend_helper_for(e)
            if extend_helper is not None:
                return ast.Call(
                    func=ast.Name(id=extend_helper, ctx=ast.Load()),
                    args=[recv, *[self.translate_expr(a) for a in e.args]],
                    keywords=[],
                )
            if self._is_user_method_call(e):
                return ast.Call(
                    func=ast.Attribute(value=recv, attr=e.method, ctx=ast.Load()),
                    args=[self.translate_expr(a) for a in e.args],
                    keywords=[],
                )
            string_result = self._handle_string_methods(e, recv)
            if string_result is not None:
                return string_result
            for handler in self._method_handlers.get(e.method, ()):
                result = handler(self, e, recv)
                if result is not None:
                    return result
            return self._handle_tail_methods(e, recv)
        if isinstance(e, Field):
            if not e.name.isdigit():
                # A struct this program declares has a fixed field list: a
                # misspelled name is E003 here, not an `AttributeError` at run
                # time whose position is the whole program. A `.` after a `?.`
                # lands on the wrapper instead, which has its own member list.
                self._check_chain_result_member(e.receiver, e.name, e)
                self._check_field_exists(
                    self._known_expr_type(e.receiver),
                    e.name,
                    e,
                )
            recv = self.translate_expr(e.receiver)
            if e.name.isdigit():
                return ast.Subscript(
                    value=recv,
                    slice=ast.Constant(value=int(e.name)),
                    ctx=ast.Load(),
                )
            return ast.Attribute(value=recv, attr=e.name, ctx=ast.Load())
        if isinstance(e, Index):
            receiver = self._autoderef_chain(e.receiver)
            if receiver is not e.receiver:
                e = dataclasses.replace(e, receiver=receiver)
            recv = self.translate_expr(e.receiver)
            if isinstance(e.index, Range):
                return ast.Call(
                    func=ast.Name(id="_rust_slice", ctx=ast.Load()),
                    args=[
                        recv,
                        self.translate_opt_expr(e.index.start)
                        or ast.Constant(value=None),
                        self.translate_opt_expr(e.index.end)
                        or ast.Constant(value=None),
                    ],
                    keywords=[],
                )
            index_type = self._known_expr_type(e.index)
            self._check_type_boundary(
                index_type,
                "usize",
                e.index.line,
                e.index.col,
                getattr(e.index, "span", None),
            )
            idx = self.translate_expr(e.index)
            return ast.Call(
                func=ast.Name(id="_at", ctx=ast.Load()),
                args=[recv, idx, *self._position_args(e)],
                keywords=[],
            )
        if isinstance(e, TupleExpr):
            elts: list[ast.expr] = [self.translate_expr(x) for x in e.elems]
            return ast.Tuple(elts=elts, ctx=ast.Load())
        if isinstance(e, ArrayExpr):
            elts: list[ast.expr] = [self.translate_expr(x) for x in e.elems]
            return ast.List(elts=elts, ctx=ast.Load())
        if isinstance(e, RepeatArray):
            elem = self.translate_expr(e.elem)
            count = self.translate_expr(e.count)
            return ast.BinOp(
                left=ast.List(elts=[elem], ctx=ast.Load()),
                op=ast.Mult(),
                right=count,
            )
        if isinstance(e, StructLiteral):
            return self._translate_struct_literal(e)
        if isinstance(e, IfLet):
            return self._translate_iflet_expr(e)
        if isinstance(e, IfExpr):
            return ast.IfExp(
                test=self.translate_expr(e.cond),
                body=self._translate_block_expr(e.then_block),
                orelse=self._translate_else_expr(e.else_branch),
            )
        if isinstance(e, MatchExpr):
            return self._translate_match_expr(e)
        if isinstance(e, Closure):
            return self._translate_closure(e)
        if isinstance(e, Range):
            args: list[ast.expr] = []
            if e.start is not None:
                args.append(self.translate_expr(e.start))
            else:
                args.append(ast.Constant(value=0))
            if e.end is not None:
                end = self.translate_expr(e.end)
                if e.inclusive:
                    end = ast.BinOp(
                        left=end,
                        op=ast.Add(),
                        right=ast.Constant(value=1),
                    )
                args.append(end)
            return ast.Call(
                func=ast.Name(id="range", ctx=ast.Load()),
                args=args,
                keywords=[],
            )
        if isinstance(e, Cast):
            return self.translate_cast(e)
        if isinstance(e, Return):
            raise TranslateError("Return is a statement here", e.line, e.col)
        if isinstance(e, MacroCall):
            return self._translate_macro(e)
        if isinstance(e, Await):
            if self._async_fn_depth <= 0:
                raise TranslateError(
                    "`await` outside an `async fn`: wrap the caller in `async fn` "
                    "and drive it with `block_on`",
                    e.line,
                    e.col,
                )
            return ast.Await(value=self.translate_expr(e.expr))
        if isinstance(e, Try):
            from backends.errors import TryOnOptionError

            subject_type = self._known_expr_type(e.expr)
            if isinstance(e.expr, OptChain) or subject_type == "Option":
                raise TryOnOptionError(
                    "`?` cannot unwrap an `Option`: this lane has no "
                    "Option-returning early-exit wrapper",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            if isinstance(e.expr, MethodCall) and e.expr.method == "parse":
                value = self.translate_expr(e.expr.receiver)
                result = ast.Call(
                    func=ast.Name(id="_result_parse", ctx=ast.Load()),
                    args=[value],
                    keywords=[],
                )
            else:
                result = self.translate_expr(e.expr)
            return ast.Call(
                func=ast.Attribute(
                    value=result,
                    attr="__try__",
                    ctx=ast.Load(),
                ),
                args=[],
                keywords=[],
            )
        if isinstance(e, Raise):
            return ast.Call(
                func=ast.Name(id="_raise", ctx=ast.Load()),
                args=[self.translate_expr(e.value)],
                keywords=[
                    ast.keyword(arg="line", value=ast.Constant(value=e.line)),
                    ast.keyword(arg="col", value=ast.Constant(value=e.col)),
                ],
            )
        if isinstance(e, TryBlock):
            # `try { ... }` is `Result<T, E>`: `?` inside raises the sentinel,
            # `_result_block` turns it into `Err(e)` and the tail into `Ok(v)`.
            # `return`, `break` and `continue` cannot cross the lambda that
            # carries the body, and are refused by name rather than escaping
            # the wrong function.
            return ast.Call(
                func=ast.Name(id="_result_block", ctx=ast.Load()),
                args=[
                    ast.Lambda(
                        args=ast.arguments(
                            posonlyargs=[],
                            args=[],
                            vararg=None,
                            kwonlyargs=[],
                            kw_defaults=[],
                            kwarg=None,
                            defaults=[],
                        ),
                        body=self._translate_block_expr(e.block, "`try` block"),
                    )
                ],
                keywords=[],
            )
        if isinstance(e, Return) and e.label_id is not None:
            raise TranslateError(
                "the python backend cannot lower a labelled `return` in this "
                "expression position; bind the labelled block with `let`, "
                "assign it, or make it the function or branch tail",
                e.line,
                e.col,
                getattr(e, "span", None),
            )
        if isinstance(e, Block):
            if e.label_id is not None:
                raise TranslateError(
                    f"the python backend can lower `{e.label or ''}: {{ ... }}` "
                    "as a `let` initialiser, an assignment value, a statement, "
                    "or a function/branch tail",
                    e.line,
                    e.col,
                    getattr(e, "span", None),
                )
            return self._translate_block_expr(e)
        if isinstance(e, (Loop, While, WhileLet, For)):
            return ast.Constant(value=None)
        raise TranslateError(
            f"unsupported expression {type(e).__name__}",
            getattr(e, "line", 0),
            getattr(e, "col", 0),
        )

    def _translate_unary(self, e: Unary) -> ast.expr:
        if (
            e.op == "&mut"
            and isinstance(e.operand, Ident)
            and e.operand.name in self._cell_bindings
        ):
            return ast.Name(id=e.operand.name, ctx=ast.Load())
        if (
            e.op == "*"
            and isinstance(e.operand, Ident)
            and e.operand.name in self._cell_bindings
        ):
            return ast.Call(
                func=ast.Name(id="_polyglot_deref", ctx=ast.Load()),
                args=[ast.Name(id=e.operand.name, ctx=ast.Load())],
                keywords=[],
            )
        operand = self.translate_expr(e.operand)
        if e.op == "-":
            return ast.UnaryOp(op=ast.USub(), operand=operand)
        if e.op == "!":
            return ast.UnaryOp(op=ast.Not(), operand=operand)
        if e.op == "*":
            return ast.Call(
                func=ast.Name(id="_polyglot_deref", ctx=ast.Load()),
                args=[operand],
                keywords=[],
            )
        if e.op == "&mut":
            if isinstance(e.operand, Ident) and e.operand.name in self._cell_bindings:
                return ast.Name(id=e.operand.name, ctx=ast.Load())
            # A mutable borrow of a place has to remain a handle, not a copy:
            # `*r = v` must write the field or element the borrow names.
            if isinstance(e.operand, Field):
                return ast.Call(
                    func=ast.Name(id="_field_ref", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.operand.receiver),
                        ast.Constant(value=e.operand.name),
                    ],
                    keywords=[],
                )
            if isinstance(e.operand, Index):
                return ast.Call(
                    func=ast.Name(id="_index_ref", ctx=ast.Load()),
                    args=[
                        self.translate_expr(e.operand.receiver),
                        self.translate_expr(e.operand.index),
                    ],
                    keywords=[],
                )
            return operand
        if e.op == "&":
            return operand
        raise TranslateError(f"unknown unary op {e.op}", e.line, e.col)

    def _translate_binary(self, e: Binary) -> ast.expr:
        node = self._translate_binary_raw(e)
        # Fixed-width arithmetic wraps to its declared width.  Ops on i64 /
        # usize stay arbitrary precision in the Python backend (SPEC 8.1.1),
        # but narrower types have explicit wrapping tests and must match the
        # native/JIT behaviour.
        if e.op in {"+", "-", "*", "/", "%", "&", "|", "^"}:
            operand_type = self._known_expr_type(e.left) or self._known_expr_type(
                e.right
            )
            if operand_type in _INT_TYPE_BITS:
                bits, _signed = _INT_TYPE_BITS[operand_type]
                if bits < 64:
                    return ast.Call(
                        func=ast.Name(id=f"_cast_{operand_type}", ctx=ast.Load()),
                        args=[node],
                        keywords=[],
                    )
        return node

    def _check_orderable(self, e: Binary) -> None:
        """Refuse `a < b` on a struct that never promised an order.

        Python answers a bare `TypeError` at run time with no source position;
        Rust refuses at compile time. The struct's derive list is known from
        pass 1, so the refusal can name the missing trait and the fix.
        """
        if e.op not in {"<", ">", "<=", ">="}:
            return
        for side in (e.left, e.right):
            try:
                struct = self._known_expr_type(side)
            except TranslateError:
                # An operand the type pass cannot name keeps its old path: a
                # missing static type is not evidence of a missing `Ord`.
                continue
            if struct is None or struct not in self.struct_names:
                continue
            traits = self._declared_traits.get(struct, set())
            if {"Ord", "PartialOrd"} & traits:
                continue
            manual = {"Ord", "PartialOrd"} & self._manual_traits.get(struct, set())
            if manual:
                raise TraitBoundError(
                    f"cannot order `{struct}`: `{e.op}` needs `Ord`, and a "
                    f"hand-written `impl Ord` does not lower to `{e.op}`",
                    e.line,
                    e.col,
                    f"write `#[derive(Ord)]` on `struct {struct}` instead of "
                    "an `impl Ord` body",
                    getattr(e, "span", None),
                )
            raise TraitBoundError(
                f"cannot order `{struct}`: `{e.op}` needs `Ord`, and `{struct}` "
                "derives no order",
                e.line,
                e.col,
                f"add `#[derive(Ord)]` to `struct {struct}`",
                getattr(e, "span", None),
            )

    def _translate_binary_raw(self, e: Binary) -> ast.expr:
        self._check_orderable(e)
        left = self.translate_expr(e.left)
        right = self.translate_expr(e.right)
        if e.op == "+":
            return ast.BinOp(left=left, op=ast.Add(), right=right)
        if e.op == "-":
            return ast.BinOp(left=left, op=ast.Sub(), right=right)
        if e.op == "*":
            return ast.BinOp(left=left, op=ast.Mult(), right=right)
        if e.op == "/":
            return ast.Call(
                func=ast.Name(id="_div", ctx=ast.Load()),
                args=[left, right, *self._position_args(e)],
                keywords=[],
            )
        if e.op == "%":
            return ast.Call(
                func=ast.Name(id="_mod", ctx=ast.Load()),
                args=[left, right, *self._position_args(e)],
                keywords=[],
            )
        if e.op == "==":
            return ast.Compare(left=left, ops=[ast.Eq()], comparators=[right])
        if e.op == "!=":
            return ast.Compare(left=left, ops=[ast.NotEq()], comparators=[right])
        if e.op == "<":
            return ast.Compare(left=left, ops=[ast.Lt()], comparators=[right])
        if e.op == ">":
            return ast.Compare(left=left, ops=[ast.Gt()], comparators=[right])
        if e.op == "<=":
            return ast.Compare(left=left, ops=[ast.LtE()], comparators=[right])
        if e.op == ">=":
            return ast.Compare(left=left, ops=[ast.GtE()], comparators=[right])
        if e.op == "&&":
            return ast.BoolOp(op=ast.And(), values=[left, right])
        if e.op == "||":
            return ast.BoolOp(op=ast.Or(), values=[left, right])
        if e.op == "&":
            return ast.BinOp(left=left, op=ast.BitAnd(), right=right)
        if e.op == "|":
            return ast.BinOp(left=left, op=ast.BitOr(), right=right)
        if e.op == "^":
            return ast.BinOp(left=left, op=ast.BitXor(), right=right)
        raise TranslateError(f"unknown binary op {e.op}", e.line, e.col)

    def _translate_struct_literal(self, e: StructLiteral) -> ast.expr:
        name = e.path.split("::")[-1]
        explicit_names = [key for key, _value in e.fields]
        rest_fields: ast.expr | None = None
        if e.rest is not None:
            rest_fields = ast.Call(
                func=ast.Name(id="_struct_rest", ctx=ast.Load()),
                args=[
                    self.translate_expr(e.rest),
                    ast.List(
                        elts=[ast.Constant(value=key) for key in explicit_names],
                        ctx=ast.Load(),
                    ),
                ],
                keywords=[],
            )
        if name in self.union_names:
            kinds = self.union_field_kinds[name]
            if len(e.fields) != 1:
                raise TranslateError(
                    f"union {name} literal needs exactly one field, got "
                    f"{len(e.fields)}",
                    e.line,
                    e.col,
                )
            key, value = e.fields[0]
            if key not in kinds:
                from compiler.core.suggest import did_you_mean

                raise TranslateError(
                    f"union {name} has no field {key!r}; fields: "
                    + ", ".join(sorted(kinds)),
                    e.line,
                    e.col,
                    suggestions=did_you_mean(key, kinds),
                    name=key,
                )
            node = self.union_field_type_nodes[name].get(key)
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=[],
                keywords=[
                    ast.keyword(
                        arg=key,
                        value=self._lower_to_type(value, node),
                    )
                ],
            )
        if name in self.struct_names:
            field_types = self.struct_field_type_nodes.get(name, {})
            keywords: list[ast.keyword] = []
            for key, value in e.fields:
                translated = self._lower_to_type(value, field_types.get(key))
                keywords.append(ast.keyword(arg=key, value=translated))
            if rest_fields is not None:
                keywords.append(ast.keyword(arg=None, value=rest_fields))
            return ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=[],
                keywords=keywords,
            )
        keys: list[ast.expr | None] = [ast.Constant(value=k) for k, _ in e.fields]
        values: list[ast.expr] = [self.translate_expr(v) for _, v in e.fields]
        if rest_fields is not None:
            keys.insert(0, None)
            values.insert(0, rest_fields)
        return ast.Dict(keys=keys, values=values)

    def _translate_lvalue(
        self,
        e: Expr,
    ) -> ast.Name | ast.Attribute | ast.Subscript:
        if isinstance(e, Ident):
            slot = self._static_slots.get(e.name)
            if slot is not None:
                return ast.Attribute(
                    value=ast.Name(id=slot, ctx=ast.Load()),
                    attr="value",
                    ctx=ast.Store(),
                )
            return ast.Name(id=e.name, ctx=ast.Store())
        if isinstance(e, Field):
            if not e.name.isdigit():
                # The store path gets the same field check as the load path:
                # `s.missing = 1` is the same typo, one statement later. A chain
                # result has no writable field, so the wrapper list answers first.
                self._check_chain_result_member(e.receiver, e.name, e)
                self._check_field_exists(
                    self._known_expr_type(e.receiver),
                    e.name,
                    e,
                )
            recv = self.translate_expr(e.receiver)
            if e.name.isdigit():
                return ast.Subscript(
                    value=recv,
                    slice=ast.Constant(value=int(e.name)),
                    ctx=ast.Store(),
                )
            return ast.Attribute(value=recv, attr=e.name, ctx=ast.Store())
        if isinstance(e, Index):
            recv = self.translate_expr(e.receiver)
            idx = self.translate_expr(e.index)
            return ast.Subscript(value=recv, slice=idx, ctx=ast.Store())
        raise TranslateError(
            f"unsupported lvalue {type(e).__name__}",
            getattr(e, "line", 0),
            getattr(e, "col", 0),
        )

    def _translate_else_expr(self, branch) -> ast.expr:
        if branch is None:
            return ast.Constant(value=None)
        if isinstance(branch, Block):
            if branch.stmts:
                return self._translate_block_expr(branch)
            if branch.tail is not None:
                return self.translate_expr(branch.tail)
            return ast.Constant(value=None)
        if isinstance(branch, IfExpr):
            return self.translate_expr(branch)
        return self.translate_expr(branch)

    def _translate_match_expr(self, m: MatchExpr) -> ast.expr:
        scrutinee_type = self._match_scrutinee_type(m)
        warn_match_issues(
            m,
            scrutinee_type=scrutinee_type,
        )
        temp_name = f"_polyglot_match_{self._temp_counter}"
        self._temp_counter += 1
        subject = ast.Name(id=temp_name, ctx=ast.Load())
        missing = missing_match_variants(m, scrutinee_type)
        # A match whose every arm is guarded (SPEC 4.2.3) has no static
        # fallback, so it is non-exhaustive even for scalar scrutinees.
        if not missing and not any(arm.guard is None for arm in m.arms):
            missing = (scrutinee_type or "value",)
        node: ast.expr = (
            ast.Call(
                func=ast.Name(
                    id="_runtime_non_exhaustive_match",
                    ctx=ast.Load(),
                ),
                args=[ast.Constant(value=scrutinee_type)],
                keywords=[],
            )
            if missing
            else ast.Constant(value=None)
        )
        for arm in reversed(m.arms):
            self._validate_pattern_bindings(arm.pattern)
            test, bindings = self._pattern_test_bindings(
                arm.pattern,
                subject,
                scrutinee_type,
            )
            if isinstance(arm.body, Block):
                if arm.body.stmts:
                    body: ast.expr = self._translate_block_expr(arm.body)
                else:
                    body = (
                        self.translate_expr(arm.body.tail)
                        if arm.body.tail is not None
                        else ast.Constant(value=None)
                    )
            else:
                body = self.translate_expr(arm.body)
            if bindings:
                guarded = body
                if arm.guard is not None:
                    guarded = ast.IfExp(
                        test=self.translate_expr(arm.guard),
                        body=body,
                        orelse=node,
                    )
                body = ast.Call(
                    func=ast.Lambda(
                        args=ast.arguments(
                            posonlyargs=[],
                            args=[ast.arg(arg=name) for name in bindings],
                            kwonlyargs=[],
                            kw_defaults=[],
                            defaults=[],
                        ),
                        body=guarded,
                    ),
                    args=list(bindings.values()),
                    keywords=[],
                )
                node = ast.IfExp(test=test, body=body, orelse=node)
            else:
                if arm.guard is not None:
                    test = self._and_pattern_tests(
                        [
                            test,
                            self.translate_expr(arm.guard),
                        ]
                    )
                node = ast.IfExp(test=test, body=body, orelse=node)
        return ast.Call(
            func=ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[ast.arg(arg=temp_name)],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[],
                ),
                body=node,
            ),
            args=[self.translate_expr(m.scrutinee)],
            keywords=[],
        )

    def _match_scrutinee_type(self, match: MatchExpr) -> str | None:
        if isinstance(match.scrutinee, Ident):
            return self._binding_types.get(match.scrutinee.name)
        return self._expr_variant_type(match.scrutinee)

    def _is_iterator_expr(self, expr: Expr) -> bool:
        """True when the expression is a collection iterator, not an Option."""
        expr = expr.inner if isinstance(expr, Paren) else expr
        if isinstance(expr, Ident):
            return self._binding_types.get(expr.name) == "Iterator"
        if isinstance(expr, MethodCall):
            if expr.method in {
                "iter",
                "iter_mut",
                "into_iter",
                "map",
                "filter",
                "filter_map",
                "take_while",
                "skip_while",
                "enumerate",
                "zip",
                "chain",
                "rev",
                "take",
                "skip",
                "step_by",
            }:
                if expr.method in {"iter", "iter_mut", "into_iter"}:
                    return True
                return self._is_iterator_expr(expr.receiver)
            return False
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            if expr.func.name == "iter":
                return True
            return self._function_return_types.get(expr.func.name) == "Iterator"
        return False

    def _option_result_type(self, expr: Expr) -> str | None:
        """Return ``"Option"``/``"Result"`` when the receiver kind is known."""
        if isinstance(expr, Ident):
            kind = self._binding_types.get(expr.name)
            return kind if kind in {"Option", "Result"} else None
        if isinstance(expr, Paren):
            return self._option_result_type(expr.inner)
        kind = self._expr_variant_type(expr)
        return kind if kind in {"Option", "Result"} else None

    def _expr_variant_type(self, expr: Expr) -> str | None:
        if isinstance(expr, (OptionSome, OptionNone)):
            return "Option"
        if isinstance(expr, (ResultOk, ResultErr)):
            return "Result"
        if isinstance(expr, Call) and isinstance(expr.func, Ident):
            return self._function_return_types.get(expr.func.name)
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and len(expr.func.segments) == 1
        ):
            return self._function_return_types.get(expr.func.segments[0])
        if isinstance(expr, MethodCall) and expr.method in {
            "pop",
            "next",
            "checked_add",
            "checked_sub",
            "checked_mul",
        }:
            return "Option"
        if isinstance(expr, Path) and expr.segments[:1] == ["HashMap"]:
            return "HashMap"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments == ["HashMap", "new"]
        ):
            return "HashMap"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments == ["BTreeMap", "new"]
        ):
            return "BTreeMap"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments in (["HashSet", "new"], ["BTreeSet", "new"])
        ):
            return "HashSet"
        if isinstance(expr, MethodCall):
            if expr.method in {"map", "map_err", "and_then", "or_else", "filter"}:
                kind = self._option_result_type(expr.receiver)
                if kind is not None:
                    return kind
            inferred = self.infer_type(expr)
            if inferred is not None:
                return inferred
            if isinstance(expr.receiver, MethodCall):
                return self._expr_variant_type(expr.receiver)
        return None

    def _expr_struct_type(self, expr: Expr) -> str | None:
        """Resolve the struct type of an expression when it is known."""
        if isinstance(expr, Ident):
            if expr.name == "self" and self._current_impl_type is not None:
                return self._current_impl_type
            return self._binding_types.get(expr.name)
        if isinstance(expr, StructLiteral):
            return expr.path
        if isinstance(expr, Paren):
            return self._expr_struct_type(expr.inner)
        if isinstance(expr, Field):
            owner = self._expr_struct_type(expr.receiver)
            if owner is None:
                return None
            return self.struct_field_types.get(owner, {}).get(expr.name)
        if isinstance(expr, Call) and isinstance(expr.func, Path):
            segments = expr.func.segments
            if len(segments) >= 2:
                target = segments[-2]
                if target == "Self" and self._current_impl_type is not None:
                    target = self._current_impl_type
                return self._method_return_types.get((target, segments[-1]))
        return None

    def _is_hashmap_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Ident):
            binding = self._binding_types.get(expr.name)
            return bool(binding) and binding.split(":", 1)[0] == "HashMap"
        if isinstance(expr, Field):
            owner = self._expr_struct_type(expr.receiver)
            if owner is None:
                return False
            fields = self.struct_field_types.get(owner, {})
            return fields.get(expr.name) == "HashMap"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments == ["HashMap", "new"]
        ):
            return True
        if isinstance(expr, Paren):
            return self._is_hashmap_expr(expr.inner)
        return False

    def _is_hashset_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Ident):
            return self._binding_types.get(expr.name) == "HashSet"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments in (["HashSet", "new"], ["BTreeSet", "new"])
        ):
            return True
        if isinstance(expr, Paren):
            return self._is_hashset_expr(expr.inner)
        return False

    def _is_btreemap_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Ident):
            binding = self._binding_types.get(expr.name)
            return bool(binding) and binding.split(":", 1)[0] == "BTreeMap"
        if (
            isinstance(expr, Call)
            and isinstance(expr.func, Path)
            and expr.func.segments == ["BTreeMap", "new"]
        ):
            return True
        if isinstance(expr, Paren):
            return self._is_btreemap_expr(expr.inner)
        return False

    def _is_map_entry_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Paren):
            return self._is_map_entry_expr(expr.inner)
        if isinstance(expr, MethodCall):
            if expr.method == "entry":
                return self._is_hashmap_expr(expr.receiver)
            if expr.method == "and_modify":
                return self._is_map_entry_expr(expr.receiver)
        return False

    def _map_value_type_for_entry(self, expr: Expr) -> str | None:
        """Resolve the value type of the map behind an Entry receiver."""
        if isinstance(expr, Paren):
            return self._map_value_type_for_entry(expr.inner)
        if isinstance(expr, MethodCall):
            if expr.method == "entry":
                if isinstance(expr.receiver, Ident):
                    return self._map_value_types.get(expr.receiver.name)
                return None
            if expr.method == "and_modify":
                return self._map_value_type_for_entry(expr.receiver)
        return None

    def _is_map_get_mut_expr(self, expr: Expr) -> bool:
        if isinstance(expr, Paren):
            return self._is_map_get_mut_expr(expr.inner)
        return (
            isinstance(expr, MethodCall)
            and expr.method == "get_mut"
            and self._is_hashmap_expr(expr.receiver)
        )

    def _is_map_slot_expr(self, expr: Expr) -> bool:
        """Return whether ``expr`` evaluates to a mutable map slot.

        Python has no ``&mut V``; slots are represented by ``_MapSlot``.
        Only expressions in this set may legally appear under a ``*``
        dereference that mutates in place.
        """
        if isinstance(expr, Ident):
            return expr.name in self._slot_bindings
        if isinstance(expr, Paren):
            return self._is_map_slot_expr(expr.inner)
        if isinstance(expr, MethodCall):
            if expr.method in {"unwrap", "expect"}:
                return self._is_map_get_mut_expr(expr.receiver)
            if expr.method in {
                "insert",
                "or_insert",
                "or_insert_with",
                "or_insert_with_key",
                "or_default",
            }:
                return self._is_map_entry_expr(expr.receiver)
        return False

    def _is_cell_guard_expr(self, expr: Expr) -> bool:
        if isinstance(expr, MethodCall) and expr.method in {
            "borrow_mut",
            "get",
            "lock",
            "write",
            "wait",
        }:
            return True
        return isinstance(expr, Ident) and expr.name in getattr(
            self, "_cell_guard_bindings", ()
        )

    def _slot_mutation_expr(self, expr: Expr) -> ast.expr | None:
        if not isinstance(expr, (Assign, CompoundAssign)):
            return None
        if not (isinstance(expr.target, Unary) and expr.target.op == "*"):
            return None
        if not self._is_map_slot_expr(expr.target.operand):
            raise TranslateError(
                "dereference assignment target is not a mutable map slot",
                expr.line,
                expr.col,
            )
        if isinstance(expr, CompoundAssign) and expr.op[0] not in "+-*/":
            raise TranslateError(
                f"unsupported compound assign op {expr.op!r}",
                expr.line,
                expr.col,
            )
        operand = self.translate_expr(expr.target.operand)
        value = self.translate_expr(expr.value)
        name = "_map_slot_set" if isinstance(expr, Assign) else "_map_slot_aug"
        values = [operand, value]
        if isinstance(expr, CompoundAssign):
            values.append(ast.Constant(value=expr.op[0]))
        return ast.Call(
            func=ast.Name(id=name, ctx=ast.Load()),
            args=values,
            keywords=[],
        )

    def _member_ref_expr(
        self, receiver: str, member: str, element_type: str | None
    ) -> ast.expr:
        """Lower `&.member` for one receiver.

        When the element type is known and the language has a method of that
        name (`&.len` over `String`), the ordinary method lowering is right.
        Otherwise the member may be a struct field, and only the runtime can
        tell a field from a method, so the lookup goes through `_member_ref`.
        """
        marker = "_member_ref_receiver"
        call = MethodCall(0, 0, Ident(0, 0, marker), member, [], [])
        previous = self._binding_types.get(marker)
        if element_type is not None:
            self._binding_types[marker] = element_type
        try:
            lowered = self.translate_expr(call)
        finally:
            if previous is None:
                self._binding_types.pop(marker, None)
            else:
                self._binding_types[marker] = previous
        plain_attribute = (
            isinstance(lowered, ast.Call)
            and isinstance(lowered.func, ast.Attribute)
            and lowered.func.attr == member
            and isinstance(lowered.func.value, ast.Name)
            and lowered.func.value.id == marker
            and not lowered.args
        )
        if not plain_attribute:
            return _RenameLoads({marker: receiver}).visit(lowered)
        return ast.Call(
            func=ast.Name(id="_member_ref", ctx=ast.Load()),
            args=[ast.Name(id=receiver, ctx=ast.Load()), ast.Constant(value=member)],
            keywords=[],
        )

    def _element_type_name(self, expr: Expr) -> str | None:
        """The `T` in a `Vec<T>` receiver, when it is known."""
        text = self._known_expr_type(expr)
        if not text or not text.startswith("Vec<") or not text.endswith(">"):
            return None
        return text[4:-1]

    def _method_ref_body(
        self, c: Closure, param_names: list[str]
    ) -> tuple[str, str] | None:
        """The `(receiver, member)` of a `&.member` closure, or None.

        The parser gives these one parameter named after the marker and a body
        that calls the member on it; no other closure lowers this way.
        """
        if len(param_names) != 1 or len(c.params) != 1:
            return None
        receiver = param_names[0]
        if not receiver.startswith("_method_ref"):
            return None
        body = c.body.tail if isinstance(c.body, Block) else c.body
        if not isinstance(body, MethodCall) or body.args:
            return None
        if not isinstance(body.receiver, Ident) or body.receiver.name != receiver:
            return None
        return receiver, body.method

    def _translate_closure(self, c: Closure) -> ast.Lambda:
        args: list[ast.arg] = []
        param_names: list[str] = []
        for index, (pat, _ty) in enumerate(c.params):
            if isinstance(pat, PatWildcard):
                args.append(ast.arg(arg=f"_unused{index}", annotation=None))
                continue
            if not isinstance(pat, PatIdent):
                raise TranslateError(
                    f"unsupported closure param {type(pat).__name__}",
                    c.line,
                    c.col,
                )
            args.append(ast.arg(arg=pat.name, annotation=None))
            param_names.append(pat.name)
        method_ref = self._method_ref_body(c, param_names)
        if method_ref is not None:
            return ast.Lambda(
                args=ast.arguments(
                    posonlyargs=[],
                    args=[ast.arg(arg=method_ref[0], annotation=None)],
                    kwonlyargs=[],
                    kw_defaults=[],
                    kwarg=None,
                    defaults=[],
                ),
                body=self._member_ref_expr(method_ref[0], method_ref[1], None),
            )
        previous_slot_bindings = self._slot_bindings
        # Closure parameters passed to the entry API (`and_modify`) are
        # mutable map slots, so `*value += 1` must resolve against them.
        self._slot_bindings = set(previous_slot_bindings)
        self._slot_bindings.update(param_names)
        try:
            body_expr: ast.expr
            if isinstance(c.body, Block):
                if c.body.tail is not None:
                    if c.body.stmts:
                        # A lambda cannot carry statements. Dropping them
                        # would silently change the meaning, so refuse instead.
                        raise TranslateError(
                            "a closure body with statements is not supported on "
                            "the Python backend; name the body as a function",
                            c.line,
                            c.col,
                        )
                    body_expr = self.translate_expr(c.body.tail)
                elif len(c.body.stmts) == 1:
                    stmt = c.body.stmts[0]
                    mutation = (
                        self._slot_mutation_expr(stmt.expr)
                        if isinstance(stmt, ExprStmt)
                        else None
                    )
                    if mutation is None and _has_effect(stmt):
                        # `|| { total = total + 1; }` used to become
                        # `lambda: None`: the write vanished and the variable
                        # kept its old value, with no diagnostic anywhere.
                        raise TranslateError(
                            "a closure body that runs a statement cannot be "
                            "carried by the Python lane; name the body as a "
                            "function and call it, or keep the body to one "
                            "expression",
                            c.line,
                            c.col,
                        )
                    body_expr = (
                        mutation if mutation is not None else ast.Constant(value=None)
                    )
                else:
                    if any(_has_effect(stmt) for stmt in c.body.stmts):
                        raise TranslateError(
                            "a closure body that runs several statements cannot "
                            "be carried by the Python lane; name the body as a "
                            "function and call it",
                            c.line,
                            c.col,
                        )
                    body_expr = ast.Constant(value=None)
            else:
                mutation = self._slot_mutation_expr(c.body)
                body_expr = (
                    mutation if mutation is not None else self.translate_expr(c.body)
                )
        finally:
            self._slot_bindings = previous_slot_bindings
        defaults: list[ast.expr] = []
        if c.is_move:
            # `move` captures by value at creation. A Python closure reads the
            # variable cell later, so the value is snapshotted into a default
            # argument and the body reads the snapshot: `|| n` becomes
            # `lambda __cap0, __cap0=n: __cap0`.
            captures = self._free_closure_names(body_expr, set(param_names))
            if captures:
                mapping = {
                    name: self._move_capture_arg(index)
                    for index, name in enumerate(captures)
                }
                body_expr = _RenameLoads(mapping).visit(body_expr)
                for index, name in enumerate(captures):
                    args.append(ast.arg(arg=self._move_capture_arg(index)))
                    defaults.append(ast.Name(id=name, ctx=ast.Load()))
        return ast.Lambda(
            args=ast.arguments(
                posonlyargs=[],
                args=args,
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=list(defaults),
            ),
            body=body_expr,
        )

    @staticmethod
    def _move_capture_arg(index: int) -> str:
        return f"__cap{index}"

    def _free_closure_names(self, body: ast.expr, params: set[str]) -> list[str]:
        """Names a closure reads but does not bind, in a stable order."""
        loads: set[str] = set()
        binds: set[str] = set()

        class _Scan(ast.NodeVisitor):
            def visit_Name(self, node: ast.Name) -> None:
                if isinstance(node.ctx, ast.Load):
                    loads.add(node.id)
                else:
                    binds.add(node.id)

            def visit_Lambda(self, node: ast.Lambda) -> None:
                # A nested closure has its own captures; the outer snapshot
                # only needs what it reads itself.
                for arg in node.args.args:
                    binds.add(arg.arg)
                self.generic_visit(node.body)

        _Scan().visit(body)
        candidates = loads - binds - params - set(dir(builtins))
        return sorted(name for name in candidates if not name.startswith("__"))

    # ---- macros ------------------------------------------------------------

    #: `Vector::op` / `Mask::op` → (helper, arity).
    _LANE_OPS: ClassVar[dict[tuple[str, str], tuple[str, int]]] = {
        ("Vector", "splat"): ("_lanes_splat", 1),
        ("Vector", "add"): ("_lanes_binop", 2),
        ("Vector", "sub"): ("_lanes_binop", 2),
        ("Vector", "mul"): ("_lanes_binop", 2),
        ("Vector", "lt"): ("_lanes_cmp", 2),
        ("Vector", "gt"): ("_lanes_cmp", 2),
        ("Vector", "eq"): ("_lanes_cmp", 2),
        ("Mask", "select"): ("_mask_select", 3),
        ("Mask", "any"): ("_mask_any", 1),
        ("Mask", "all"): ("_mask_all", 1),
        ("Mask", "count"): ("_mask_count", 1),
    }

    def _lane_count(self, size: Expr) -> int:
        if isinstance(size, LitInt):
            return int(size.value)
        raise TranslateError(
            "a lane count is a literal here; `Vector<T, N>` needs `N` as a "
            "number, not a value computed at run time",
            getattr(size, "line", 0),
            getattr(size, "col", 0),
        )

    def _lane_call(self, e: Call) -> ast.expr | None:
        """Translate a `Vector::`/`Mask::` call into its runtime helper."""
        assert isinstance(e.func, Path)
        key = (e.func.segments[0], e.func.segments[1])
        entry = self._LANE_OPS.get(key)
        if entry is None:
            return None
        helper, arity = entry
        if len(e.args) != arity:
            raise TranslateError(
                f"`{key[0]}::{key[1]}` takes {arity} argument(s), but "
                f"{len(e.args)} were given",
                e.line,
                e.col,
            )
        args = [self.translate_expr(a) for a in e.args]
        if key == ("Vector", "splat"):
            if not self._lane_hint or self._lane_hint[0] != "Vector":
                raise TranslateError(
                    "`Vector::splat` needs the lane count and element type, so "
                    "the binding has to say them: `let a: Vector<f64, 4> = "
                    "Vector::splat(1.0);`",
                    e.line,
                    e.col,
                )
            _, count, elem = self._lane_hint
            args = [args[0], ast.Constant(value=count), ast.Constant(value=elem)]
        elif (
            len(args) == 2
            and key[0] == "Vector"
            and key[1] in {"add", "sub", "mul", "lt", "gt", "eq"}
        ):
            args.append(ast.Constant(value=key[1]))
        return ast.Call(
            func=ast.Name(id=helper, ctx=ast.Load()), args=args, keywords=[]
        )

    def _parse_macro_fragment(self, text: str, m: MacroCall, what: str) -> ast.expr:
        """Parse an expression out of an opaque macro token stream.

        Braced macros arrive as raw text, so the only way to give an arm a real
        AST (and therefore the backend's own lowering) is to parse it again in
        the shape it would have had inside a `let`.
        """

        source = f"fn __macro_fragment() {{ let __fragment = {text}; }}"
        try:
            program = parse(lex(source))
        except Exception as error:
            raise TranslateError(
                f"`{m.path}!` cannot read the {what} `{text}`: {error}",
                m.line,
                m.col,
            ) from None
        statement = program.items[0].body.stmts[0]
        return self.translate_expr(statement.value)

    def _split_top_level(self, text: str, separator: str) -> list[str]:
        """Split on a separator that is not nested in brackets."""

        parts: list[str] = []
        depth = 0
        start = 0
        index = 0
        while index < len(text):
            character = text[index]
            if character in "([{":
                depth += 1
            elif character in ")]}":
                depth -= 1
            elif depth == 0 and text.startswith(separator, index):
                parts.append(text[start:index])
                index += len(separator)
                start = index
                continue
            index += 1
        parts.append(text[start:])
        return [part.strip() for part in parts if part.strip()]

    def _translate_select(self, m: MacroCall) -> ast.expr:
        # Arm bindings exist only as macro token text, so the strict name check
        # (which reads the pre-expansion AST) would flag `q` in `q => q`.
        previous_macro = getattr(self, "_in_macro", False)
        self._in_macro = True
        try:
            return self._translate_select_arms(m)
        finally:
            self._in_macro = previous_macro

    def _translate_select_arms(self, m: MacroCall) -> ast.expr:
        """`select! { name = future => handler, ... }`, first arm to settle wins."""

        raw = m.args if isinstance(m.args, str) else None
        if raw is None:
            raise TranslateError(
                "`select!` takes braces: `select! { name = future => handler }`",
                m.line,
                m.col,
            )
        arms = []
        for arm in self._split_top_level(raw, ","):
            halves = self._split_top_level(arm, "=>")
            if len(halves) != 2:
                raise TranslateError(
                    f"`select!` arm `{arm}` has no `=>` handler",
                    m.line,
                    m.col,
                )
            binding, future_text = self._split_top_level(halves[0], "=")
            if not future_text or not binding.isidentifier():
                raise TranslateError(
                    f"`select!` arm `{arm}` must bind a name: `name = future => ...`",
                    m.line,
                    m.col,
                )
            future_expr = self._parse_macro_fragment(future_text, m, "future")
            handler_expr = self._parse_macro_fragment(halves[1], m, "handler")
            arms.append(
                ast.Tuple(
                    elts=[
                        future_expr,
                        ast.Lambda(
                            args=ast.arguments(
                                posonlyargs=[],
                                args=[ast.arg(arg=binding, annotation=None)],
                                vararg=None,
                                kwonlyargs=[],
                                kw_defaults=[],
                                kwarg=None,
                                defaults=[],
                            ),
                            body=handler_expr,
                        ),
                    ],
                    ctx=ast.Load(),
                )
            )
        if not arms:
            raise TranslateError(
                "`select!` needs at least one arm",
                m.line,
                m.col,
            )
        # `select!` is used without an explicit `.await` in Rust, because the
        # macro awaits internally; lowering to a suspension keeps that shape.
        return ast.Await(
            value=ast.Call(
                func=ast.Name(id="_select", ctx=ast.Load()),
                args=[ast.List(elts=arms, ctx=ast.Load())],
                keywords=[],
            )
        )

    def _translate_macro(self, m: MacroCall) -> ast.expr:
        if m.path == "select":
            return self._translate_select(m)
        if m.path == "join":
            return ast.Call(
                func=ast.Name(id="_join", ctx=ast.Load()),
                args=[self.translate_expr(a) for a in m.args],
                keywords=[],
            )
        if m.path == "asm":
            raise TranslateError(
                "`asm!` needs a register file, and this backend compiles to "
                "another interpreter's bytecode: only the c99, zig and native "
                "backends keep a host CPU to run the template on",
                m.line,
                m.col,
            )
        if m.path == "vec":
            if isinstance(m.args, str):
                from compiler.core.lexer import TokenType
                from compiler.core.lexer import lex as _lex
                from compiler.core.parser import Parser as _Parser

                tokens = _lex(m.args)
                parser = _Parser(tokens)
                elems = []
                while not parser.at_end():
                    elems.append(parser.parse_expr())
                    if not parser.eat(TokenType.COMMA):
                        break
                return ast.List(
                    elts=[self.translate_expr(x) for x in elems],
                    ctx=ast.Load(),
                )
            return ast.List(
                elts=[self.translate_expr(a) for a in m.args],
                ctx=ast.Load(),
            )
        target = MACRO_MAP.get(m.path)
        if target is None:
            raise TranslateError(
                f"unknown macro {m.path}!",
                m.line,
                m.col,
            )
        if isinstance(m.args, str):
            raise TranslateError(
                f"macro {m.path}! with token-stream args not supported",
                m.line,
                m.col,
            )
        if m.path == "format":
            args: list[ast.expr] = [self.translate_expr(a) for a in m.args]
            if not args:
                return ast.Constant(value="")
            fmt = args[0]
            rest = args[1:]
            if isinstance(fmt, ast.Constant) and isinstance(fmt.value, str):
                debug_slots = _debug_argument_positions(fmt.value)
                rest = [
                    ast.Call(
                        func=ast.Name(id="_rust_debug", ctx=ast.Load()),
                        args=[arg],
                        keywords=[],
                    )
                    if slot in debug_slots
                    else ast.Call(
                        func=ast.Name(id="_rust_display", ctx=ast.Load()),
                        args=[arg],
                        keywords=[],
                    )
                    for slot, arg in enumerate(rest)
                ]
                fmt = ast.Constant(
                    value=_fixed_point_specs(_strip_debug_specs(fmt.value))
                )
            if rest:
                return ast.Call(
                    func=ast.Name(id="_builtin_format", ctx=ast.Load()),
                    args=[fmt, ast.List(elts=rest, ctx=ast.Load())],
                    keywords=[],
                )
            return fmt
        if m.path in ("assert", "assert_eq", "assert_ne", "panic"):
            # ``_runtime_assert`` formats the message itself, so the generic
            # print-style ``.format`` rewrite below must not run here.  The
            # trailing keywords carry the source position of the macro call so
            # a failure can report where it happened.
            return ast.Call(
                func=ast.Name(id=target, ctx=ast.Load()),
                args=[self.translate_expr(a) for a in m.args],
                keywords=[
                    ast.keyword(arg="line", value=ast.Constant(value=m.line)),
                    ast.keyword(arg="col", value=ast.Constant(value=m.col)),
                ],
            )
        args: list[ast.expr] = [self.translate_expr(a) for a in m.args]
        if m.path in ("println", "print", "eprintln", "eprint", "format"):
            if not args:
                return ast.Call(
                    func=ast.Name(id=target, ctx=ast.Load()),
                    args=[ast.Constant(value="")],
                    keywords=[],
                )
            fmt = args[0]
            if isinstance(fmt, ast.Constant) and isinstance(fmt.value, str):
                debug_slots = _debug_argument_positions(fmt.value)
                rest = [
                    ast.Call(
                        func=ast.Name(id="_rust_debug", ctx=ast.Load()),
                        args=[arg],
                        keywords=[],
                    )
                    if slot in debug_slots
                    else ast.Call(
                        func=ast.Name(id="_rust_display", ctx=ast.Load()),
                        args=[arg],
                        keywords=[],
                    )
                    for slot, arg in enumerate(args[1:])
                ]
                fmt = ast.Constant(
                    value=_fixed_point_specs(_strip_debug_specs(fmt.value))
                )
                if rest:
                    fmt = ast.Call(
                        func=ast.Attribute(value=fmt, attr="format", ctx=ast.Load()),
                        args=rest,
                        keywords=[],
                    )
                return ast.Call(
                    func=ast.Name(id=target, ctx=ast.Load()),
                    args=[fmt],
                    keywords=[],
                )
            rest = args[1:]
            if rest:
                fmt = ast.Call(
                    func=ast.Attribute(
                        value=fmt,
                        attr="format",
                        ctx=ast.Load(),
                    ),
                    args=rest,
                    keywords=[],
                )
            return ast.Call(
                func=ast.Name(id=target, ctx=ast.Load()),
                args=[fmt],
                keywords=[],
            )
        return ast.Call(
            func=ast.Name(id=target, ctx=ast.Load()),
            args=args,
            keywords=[],
        )

    # ---- types -------------------------------------------------------------

    def _type_or_object(self, ty: Type | None) -> ast.expr:
        """Return a non-None type expression, falling back to `object`."""
        if ty is None:
            return ast.Name(id="object", ctx=ast.Load())
        result = self.translate_type(ty)
        if result is None:
            return ast.Name(id="object", ctx=ast.Load())
        return result

    def translate_type(self, ty: Type | None) -> ast.expr | None:
        if ty is None:
            return None
        ty = self._resolve_alias_type(ty)
        if isinstance(ty, TypeName) and ty.name == "Box" and len(ty.args) == 1:
            inner = ty.args[0]
            if isinstance(inner, TypeDynTrait):
                return ast.Name(id="object", ctx=ast.Load())
            return self.translate_type(inner)
        if isinstance(ty, TypeName):
            if ty.name == "Gc":
                raise TranslateError(
                    "`Gc<T>` belongs to the experimental region-GC model "
                    "(SPEC 16); the placement check decides who may point "
                    "where, but no lane lowers it yet",
                    getattr(ty, "line", 0),
                    getattr(ty, "col", 0),
                )
            if ty.name in self.generic_type_names:
                return ast.Name(id="int", ctx=ast.Load())
            base = TYPE_MAP.get(ty.name, ty.name)
            if ty.name in self.generic_struct_names:
                return ast.Name(id=base, ctx=ast.Load())
            if ty.args:
                if len(ty.args) > 1:
                    slice_multi: ast.expr = ast.Tuple(
                        elts=[self._type_or_object(a) for a in ty.args],
                        ctx=ast.Load(),
                    )
                    slice_ = slice_multi
                else:
                    slice_ = self._type_or_object(ty.args[0])
                return ast.Subscript(
                    value=ast.Name(id=base, ctx=ast.Load()),
                    slice=slice_,
                    ctx=ast.Load(),
                )
            return ast.Name(id=base, ctx=ast.Load())
        if isinstance(ty, TypeRef):
            return self.translate_type(ty.inner)
        if isinstance(ty, TypeSlice):
            return ast.Subscript(
                value=ast.Name(id="list", ctx=ast.Load()),
                slice=self._type_or_object(ty.inner),
                ctx=ast.Load(),
            )
        if isinstance(ty, TypeArray):
            return ast.Subscript(
                value=ast.Name(id="list", ctx=ast.Load()),
                slice=self._type_or_object(ty.inner),
                ctx=ast.Load(),
            )
        if isinstance(ty, TypeTuple):
            elts: list[ast.expr] = [self._type_or_object(x) for x in ty.elems]
            return ast.Tuple(elts=elts, ctx=ast.Load())
        if isinstance(ty, TypeUnit):
            return ast.Constant(value=None)
        if isinstance(ty, (TypeFn, TypeImplTrait, TypeDynTrait)):
            return ast.Name(id="object", ctx=ast.Load())
        raise TranslateError(
            f"unsupported type {type(ty).__name__}",
            getattr(ty, "line", 0),
            getattr(ty, "col", 0),
        )


# ---------------------------------------------------------------------------
# Backend wrapper
# ---------------------------------------------------------------------------
class PythonBackend(BackendBase):
    """Backend that translates Rust AST to Python ast and execs it."""

    name = "python"

    def __init__(
        self,
        *,
        trusted: bool = True,
        sandbox: bool = False,
        target_width: int | None = None,
    ) -> None:
        super().__init__(trusted=trusted)
        if target_width is not None and target_width not in (32, 64):
            raise ValueError(f"target width must be 32 or 64, got {target_width}")
        self.sandbox = sandbox
        self.target_width = HOST_TARGET_WIDTH if target_width is None else target_width
        self.translator = Translator()

    def compile(self, program: Program) -> dict:
        self._check_trust()
        namespace = self.translator.compile_rust(
            program,
            sandbox=self.sandbox,
            target_width=self.target_width,
        )
        # Debuggers and build sidecars read this after a compile.  It is the
        # translator's map, not a second measurement of the same thing.
        self.last_source_map = getattr(self.translator, "source_map", None)
        return namespace


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _source_declaration_lines(program: Program) -> dict[str, int]:
    """Map a declaration name to the `.poly` line it was written on."""

    lines: dict[str, int] = {}
    for item in program.items:
        name = getattr(item, "name", None)
        line = getattr(item, "line", None)
        if isinstance(name, str) and isinstance(line, int) and line > 0:
            lines.setdefault(name, line)
        for method in getattr(item, "methods", ()) or ():
            method_name = getattr(method, "name", None)
            method_line = getattr(method, "line", None)
            if (
                isinstance(method_name, str)
                and isinstance(method_line, int)
                and method_line > 0
            ):
                lines.setdefault(method_name, method_line)
    return lines


def _set_generated_lines(node, line: int, known: dict[str, int]) -> None:
    """Stamp ``line`` on a generated node and its descendants.

    A nested definition with its own source line keeps that line; every other
    node inherits the enclosing declaration's, so a traceback and a debugger
    stop cannot name a line the writer did not write.  Python's compiler only
    needs a positive line and column, not a line that exists in the file.
    """

    node.lineno = line
    node.col_offset = 0
    # The translator may have stamped an end position on the node already;
    # a start past its end is rejected by compile(), so move both ends.
    if getattr(node, "end_lineno", None) is not None:
        node.end_lineno = line
        node.end_col_offset = 0
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            own = known.get(child.name)
            if own is not None:
                _set_generated_lines(child, own, known)
                continue
        _set_generated_lines(child, line, known)


def _apply_source_lines(module: ast.Module, program: Program) -> SourceMap:
    """Stamp `.poly` lines on the generated module and return the map."""

    from api.source_map import SourceMap

    known = _source_declaration_lines(program)
    source_map = SourceMap(source="<polyglot>")

    def visit(node) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            line = known.get(node.name)
            if line is not None:
                _set_generated_lines(node, line, known)
                source_map.add(line, line, node=node.name)
            for child in ast.iter_child_nodes(node):
                visit(child)
        else:
            for child in ast.iter_child_nodes(node):
                visit(child)

    visit(module)
    return source_map


def compile_rust(program: Program) -> dict:
    """Translate a parsed Rust Program to Python and exec it."""
    return Translator().compile_rust(program)


def translate_rust(program: Program) -> ast.Module:
    """Translate a parsed Rust Program to a Python ast.Module (no exec)."""
    return Translator().translate_program(program)


# -- selenium expansion host helpers (part 1) --
def _host_selenium_back(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    _selenium_trace(record, "back")
    try:
        record["driver"].back()
    except Exception as error:
        return _selenium_error("navigation", f"back: {error}")
    _selenium_after_navigation(record)
    return _Result.from_ok(None)


def _host_selenium_forward(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    _selenium_trace(record, "forward")
    try:
        record["driver"].forward()
    except Exception as error:
        return _selenium_error("navigation", f"forward: {error}")
    _selenium_after_navigation(record)
    return _Result.from_ok(None)


def _host_selenium_refresh(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    _selenium_trace(record, "refresh")
    try:
        record["driver"].refresh()
    except Exception as error:
        return _selenium_error("navigation", f"refresh: {error}")
    _selenium_after_navigation(record)
    return _Result.from_ok(None)


def _host_selenium_current_url(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok(record["driver"].current_url)
    except Exception as error:
        return _selenium_error("navigation", f"current url: {error}")


# register selenium expansion helpers
_FS_HOST_FUNCTIONS["__selenium_back"] = _host_selenium_back
_FS_HOST_FUNCTIONS["__selenium_forward"] = _host_selenium_forward
_FS_HOST_FUNCTIONS["__selenium_refresh"] = _host_selenium_refresh
_FS_HOST_FUNCTIONS["__selenium_current_url"] = _host_selenium_current_url


# -- selenium expansion host helpers (part 2: strategies, cookies, state) --
_SELENIUM_BY_NAMES = {
    "css": "CSS_SELECTOR",
    "xpath": "XPATH",
    "link_text": "LINK_TEXT",
    "partial_link_text": "PARTIAL_LINK_TEXT",
    "tag_name": "TAG_NAME",
    "name": "NAME",
    "class_name": "CLASS_NAME",
    "id": "ID",
}


def _selenium_find_error(imports, error, value, timeout_ms):
    InvalidSelectorException, TimeoutException = imports[0], imports[1]
    if isinstance(error, TimeoutException):
        return _selenium_error(
            "timeout", f"no element matched {value!r} within {int(timeout_ms)} ms"
        )
    if isinstance(error, InvalidSelectorException):
        return _selenium_error("invalid", f"{value!r} is not a valid selector")
    return _selenium_error("element", f"{value}: {error}")


def _selenium_css_attr_literal(value):
    text = (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\a ")
        .replace("\r", "\\d ")
    )
    return f'"{text}"'


_SELENIUM_A11Y_SCRIPT = r"""
function polyNorm(s){ return String(s||'').replace(/\s+/g,' ').trim(); }
function polyRole(el){
  var attr = el.getAttribute && el.getAttribute('role');
  if(attr && polyNorm(attr)) return polyNorm(attr).split(/\s+/)[0].toLowerCase();
  var tag = (el.tagName||'').toLowerCase();
  if(tag==='a') return el.hasAttribute('href') ? 'link' : '';
  if(tag==='input'){
    var type=(el.getAttribute('type')||'text').toLowerCase();
    if(type==='hidden') return '';
    if(type==='button'||type==='submit'||type==='reset'||type==='image') return 'button';
    if(type==='checkbox') return 'checkbox';
    if(type==='radio') return 'radio';
    if(type==='range') return 'slider';
    if(type==='number') return 'spinbutton';
    if(type==='search') return 'searchbox';
    return 'textbox';
  }
  if(tag==='select') return el.multiple ? 'listbox' : 'combobox';
  var map={button:'button',textarea:'textbox',img:'img',nav:'navigation',main:'main',header:'banner',footer:'contentinfo',form:'form',table:'table',ul:'list',ol:'list',li:'listitem',dialog:'dialog',option:'option',progress:'progressbar',output:'status',summary:'button',article:'article',section:'region',aside:'complementary',h1:'heading',h2:'heading',h3:'heading',h4:'heading',h5:'heading',h6:'heading'};
  return map[tag] || '';
}
function polyName(el){
  var labelled = el.getAttribute && el.getAttribute('aria-labelledby');
  if(labelled){
    var parts=[], ids=labelled.split(/\s+/);
    for(var j=0;j<ids.length;j++){ var n=document.getElementById(ids[j]); if(n) parts.push(polyNorm(n.textContent)); }
    var joined=polyNorm(parts.join(' '));
    if(joined) return joined;
  }
  var label = el.getAttribute && el.getAttribute('aria-label');
  if(label && polyNorm(label)) return polyNorm(label);
  var tag=(el.tagName||'').toLowerCase();
  if(tag==='img'){ var alt=el.getAttribute('alt'); if(alt) return polyNorm(alt); }
  if(tag==='input' || tag==='select' || tag==='textarea'){
    if(el.labels && el.labels.length){ var ls=[]; for(var i=0;i<el.labels.length;i++) ls.push(polyNorm(el.labels[i].textContent)); var ln=polyNorm(ls.join(' ')); if(ln) return ln; }
    var id=el.getAttribute('id');
    if(id){
      var labels=document.querySelectorAll('label[for="'+id.replace(/"/g,'\\"')+'"]');
      if(labels.length){ var ls2=[]; for(var k=0;k<labels.length;k++) ls2.push(polyNorm(labels[k].textContent)); var ln2=polyNorm(ls2.join(' ')); if(ln2) return ln2; }
    }
    var type=(el.getAttribute('type')||'').toLowerCase();
    if(type==='button'||type==='submit'||type==='reset'){ var v=el.getAttribute('value'); if(v) return polyNorm(v); }
    return '';
  }
  var title=el.getAttribute && el.getAttribute('title');
  if(title && polyNorm(title) && (tag==='button'||tag==='a')) return polyNorm(title);
  return polyNorm(el.innerText || el.textContent || '');
}
function polyElements(root){
  var out=[];
  function walk(node){
    var els=node.querySelectorAll ? node.querySelectorAll('*') : [];
    for(var i=0;i<els.length;i++){
      var el=els[i];
      out.push(el);
      if(el.shadowRoot) walk(el.shadowRoot);
      if((el.tagName||'').toLowerCase()==='iframe'){ try{ if(el.contentDocument) walk(el.contentDocument); }catch(e){} }
    }
  }
  walk(root);
  return out;
}
"""


def _selenium_a11y_find(record, key, value, timeout_ms, all_elements, base=None):
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, Stale, _By, _EC, WebDriverWait = imports
    script = (
        _SELENIUM_A11Y_SCRIPT
        + r"""
var key=arguments[0], value=arguments[1], all=arguments[2], base=arguments[3]||document;
var want=String(value).toLowerCase();
var els=polyElements(base);
var out=[];
for(var i=0;i<els.length;i++){
  var el=els[i];
  var role=polyRole(el);
  var name=polyName(el);
  var ok=false;
  if(key==='role'){ ok = role===want; }
  else if(key==='role_name'){
    var tab=String(value).indexOf('\t');
    var r=(tab>=0 ? String(value).slice(0,tab) : String(value)).toLowerCase();
    var n=(tab>=0 ? String(value).slice(tab+1) : '').toLowerCase();
    ok = role===r && name.toLowerCase()===n;
  }
  else { ok = name.toLowerCase()===want; }
  if(ok) out.push(el);
}
return all ? out : (out[0]||null);
"""
    )
    seconds = max(int(timeout_ms), 1) / 1000.0

    def probe(driver):
        result = driver.execute_script(script, key, value, bool(all_elements), base)
        if all_elements:
            return result or False
        return result if result else False

    try:
        found = WebDriverWait(record["driver"], seconds).until(probe)
    except TimeoutException:
        return _selenium_error(
            "timeout", f"no element matched {value!r} within {int(timeout_ms)} ms"
        )
    except Exception as error:
        if isinstance(error, Stale) or _selenium_is_stale(error):
            return _selenium_error("detached", "the container was replaced by the page")
        return _selenium_error("element", f"{value}: {error}")
    if all_elements:
        return _Result.from_ok(_selenium_store_elements(record, found))
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = found
    return _Result.from_ok(element_handle)


def _host_selenium_find(handle, strategy, value, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(value):
        return _selenium_error("invalid", "the selector is empty")
    key = str(strategy).strip().lower()
    if key not in _SELENIUM_BY_NAMES and key not in {
        "role",
        "role_name",
        "label",
        "placeholder",
        "test_id",
        "testid",
    }:
        return _selenium_error("unsupported", f"unknown selector strategy {strategy!r}")
    _selenium_trace(record, f"find {key} {value}")
    if key in {"role", "role_name", "label"}:
        return _selenium_a11y_find(record, key, value, timeout_ms, False)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    if key in _SELENIUM_BY_NAMES:
        locator = (getattr(By, _SELENIUM_BY_NAMES[key]), value)
    elif key == "role":
        locator = (By.XPATH, "//*[@role=" + _selenium_xpath_literal(value) + "]")
    elif key == "label":
        locator = (By.XPATH, "//*[@aria-label=" + _selenium_xpath_literal(value) + "]")
    elif key == "placeholder":
        locator = (
            By.CSS_SELECTOR,
            "[placeholder=" + _selenium_css_attr_literal(value) + "]",
        )
    else:
        locator = (
            By.CSS_SELECTOR,
            "[data-testid=" + _selenium_css_attr_literal(value) + "]",
        )
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        element = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_element_located(locator)
        )
    except Exception as error:
        return _selenium_find_error(imports, error, value, timeout_ms)
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    return _Result.from_ok(element_handle)


def _host_selenium_find_all(handle, strategy, value, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(value):
        return _selenium_error("invalid", "the selector is empty")
    key = str(strategy).strip().lower()
    if key not in _SELENIUM_BY_NAMES and key not in {
        "role",
        "role_name",
        "label",
        "placeholder",
        "test_id",
        "testid",
    }:
        return _selenium_error("unsupported", f"unknown selector strategy {strategy!r}")
    _selenium_trace(record, f"find_all {key} {value}")
    if key in {"role", "role_name", "label"}:
        return _selenium_a11y_find(record, key, value, timeout_ms, True)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    if key in _SELENIUM_BY_NAMES:
        locator = (getattr(By, _SELENIUM_BY_NAMES[key]), value)
    elif key == "role":
        locator = (By.XPATH, "//*[@role=" + _selenium_xpath_literal(value) + "]")
    elif key == "label":
        locator = (By.XPATH, "//*[@aria-label=" + _selenium_xpath_literal(value) + "]")
    elif key == "placeholder":
        locator = (
            By.CSS_SELECTOR,
            "[placeholder=" + _selenium_css_attr_literal(value) + "]",
        )
    else:
        locator = (
            By.CSS_SELECTOR,
            "[data-testid=" + _selenium_css_attr_literal(value) + "]",
        )
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        elements = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_all_elements_located(locator)
        )
    except Exception as error:
        return _selenium_find_error(imports, error, value, timeout_ms)
    return _Result.from_ok(_selenium_store_elements(record, elements))


def _host_selenium_find_in(element_handle, strategy, value, timeout_ms):
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    if not str(value):
        return _selenium_error("invalid", "the selector is empty")
    key = str(strategy).strip().lower()
    if key not in _SELENIUM_BY_NAMES and key not in {
        "role",
        "role_name",
        "label",
        "placeholder",
        "test_id",
        "testid",
    }:
        return _selenium_error("unsupported", f"unknown selector strategy {strategy!r}")
    element = owner["elements"][int(element_handle)]
    if key in {"role", "role_name", "label"}:
        return _selenium_a11y_find(owner, key, value, timeout_ms, False, element)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, Stale, By, _EC, WebDriverWait = imports
    if key in _SELENIUM_BY_NAMES:
        by = getattr(By, _SELENIUM_BY_NAMES[key])
    elif key == "role":
        by = By.XPATH
        value = "//*[@role=" + _selenium_xpath_literal(value) + "]"
    elif key == "label":
        by = By.XPATH
        value = "//*[@aria-label=" + _selenium_xpath_literal(value) + "]"
    elif key == "placeholder":
        by = By.CSS_SELECTOR
        value = "[placeholder=" + _selenium_css_attr_literal(value) + "]"
    else:
        by = By.CSS_SELECTOR
        value = "[data-testid=" + _selenium_css_attr_literal(value) + "]"
    element = owner["elements"][int(element_handle)]
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        found = WebDriverWait(element, seconds).until(
            lambda _driver: element.find_elements(by, value) or False
        )
    except Exception as error:
        if isinstance(error, Stale) or _selenium_is_stale(error):
            return _selenium_error("detached", "the container was replaced by the page")
        return _selenium_find_error(imports, error, value, timeout_ms)
    return _Result.from_ok(_selenium_store_elements(owner, found)[0])


def _host_selenium_find_all_in(element_handle, strategy, value, timeout_ms):
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    if not str(value):
        return _selenium_error("invalid", "the selector is empty")
    key = str(strategy).strip().lower()
    if key not in _SELENIUM_BY_NAMES and key not in {
        "role",
        "role_name",
        "label",
        "placeholder",
        "test_id",
        "testid",
    }:
        return _selenium_error("unsupported", f"unknown selector strategy {strategy!r}")
    element = owner["elements"][int(element_handle)]
    if key in {"role", "role_name", "label"}:
        return _selenium_a11y_find(owner, key, value, timeout_ms, True, element)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, Stale, By, _EC, WebDriverWait = imports
    if key in _SELENIUM_BY_NAMES:
        by = getattr(By, _SELENIUM_BY_NAMES[key])
    elif key == "role":
        by = By.XPATH
        value = "//*[@role=" + _selenium_xpath_literal(value) + "]"
    elif key == "label":
        by = By.XPATH
        value = "//*[@aria-label=" + _selenium_xpath_literal(value) + "]"
    elif key == "placeholder":
        by = By.CSS_SELECTOR
        value = "[placeholder=" + _selenium_css_attr_literal(value) + "]"
    else:
        by = By.CSS_SELECTOR
        value = "[data-testid=" + _selenium_css_attr_literal(value) + "]"
    element = owner["elements"][int(element_handle)]
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        found = WebDriverWait(element, seconds).until(
            lambda _driver: element.find_elements(by, value) or False
        )
    except Exception as error:
        if isinstance(error, Stale) or _selenium_is_stale(error):
            return _selenium_error("detached", "the container was replaced by the page")
        return _selenium_find_error(imports, error, value, timeout_ms)
    return _Result.from_ok(_selenium_store_elements(owner, found))


def _host_selenium_capabilities(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    caps = [
        "selector_strategies",
        "cookies",
        "local_storage",
        "session_storage",
        "window_rect",
        "element_state",
        "hover",
        "double_click",
        "submit",
        "alerts",
        "frames",
        "windows",
        "select",
        "file_upload",
        "actions",
        "waits",
        "element_screenshot",
        "css_value",
        "property",
    ]
    if record.get("kind") in {"chrome", "firefox", "edge"}:
        caps.append("downloads")
        caps.append("console_logs")
    if record.get("kind") in {"chrome", "edge"}:
        caps.append("performance_logs")
        caps.append("cdp")
        caps.append("url_blocking")
    return _Result.from_ok(",".join(caps))


def _host_selenium_get_cookies(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        items = driver.get_cookies()
    except Exception as error:
        return _selenium_error("element", f"cookies: {error}")
    lines = []
    for cookie in items:
        expiry = cookie.get("expiry", 0)
        try:
            expiry_seconds = int(expiry or 0)
        except Exception:
            expiry_seconds = 0
        lines.append(
            "\t".join(
                _selenium_escape_field(field)
                for field in [
                    str(cookie.get("name", "")),
                    str(cookie.get("value", "")),
                    str(cookie.get("domain", "")),
                    str(cookie.get("path", "")),
                    "true" if cookie.get("secure") else "false",
                    "true" if cookie.get("httpOnly") else "false",
                    str(expiry_seconds),
                    str(cookie.get("sameSite", "") or ""),
                ]
            )
        )
    return _Result.from_ok("\n".join(lines))


def _host_selenium_add_cookie_full(
    handle, name, value, domain, path, secure, http_only, expiry_sec
):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(name):
        return _selenium_error("invalid", "the cookie name is empty")
    if int(expiry_sec) < 0:
        return _selenium_error("invalid", "the cookie expiry cannot be negative")
    cookie = {"name": str(name), "value": str(value)}
    if str(domain):
        cookie["domain"] = str(domain)
    if str(path):
        cookie["path"] = str(path)
    cookie["secure"] = bool(secure)
    cookie["httpOnly"] = bool(http_only)
    if int(expiry_sec) > 0:
        cookie["expiry"] = int(expiry_sec)
    try:
        driver.add_cookie(cookie)
    except Exception as error:
        return _selenium_error("element", f"add cookie: {error}")
    return _Result.from_ok(None)


def _host_selenium_add_cookie_same_site(
    handle, name, value, domain, path, secure, http_only, expiry_sec, same_site
):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(name):
        return _selenium_error("invalid", "the cookie name is empty")
    if int(expiry_sec) < 0:
        return _selenium_error("invalid", "the cookie expiry cannot be negative")
    cookie = {"name": str(name), "value": str(value)}
    if str(domain):
        cookie["domain"] = str(domain)
    if str(path):
        cookie["path"] = str(path)
    cookie["secure"] = bool(secure)
    cookie["httpOnly"] = bool(http_only)
    if int(expiry_sec) > 0:
        cookie["expiry"] = int(expiry_sec)
    if str(same_site):
        cookie["sameSite"] = str(same_site)
    try:
        driver.add_cookie(cookie)
    except Exception as error:
        return _selenium_error("element", f"add cookie: {error}")
    return _Result.from_ok(None)


def _host_selenium_add_cookie(handle, name, value):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(name):
        return _selenium_error("invalid", "the cookie name is empty")
    try:
        driver.add_cookie({"name": str(name), "value": str(value)})
    except Exception as error:
        return _selenium_error("element", f"add cookie: {error}")
    return _Result.from_ok(None)


def _host_selenium_delete_cookie(handle, name):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(name):
        return _selenium_error("invalid", "the cookie name is empty")
    try:
        driver.delete_cookie(str(name))
    except Exception as error:
        return _selenium_error("element", f"delete cookie: {error}")
    return _Result.from_ok(None)


def _host_selenium_delete_all_cookies(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.delete_all_cookies()
    except Exception as error:
        return _selenium_error("element", f"delete cookies: {error}")
    return _Result.from_ok(None)


def _selenium_storage_area(area):
    return "localStorage" if str(area) == "local" else "sessionStorage"


def _host_selenium_get_storage(handle, area, key):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key):
        return _selenium_error("invalid", "the storage key is empty")
    try:
        value = driver.execute_script(
            f"return window.{_selenium_storage_area(area)}.getItem(arguments[0]);",
            str(key),
        )
    except Exception as error:
        return _selenium_error("element", f"storage: {error}")
    if value is None:
        return _selenium_error("element", f"no storage entry named {key!r}")
    return _Result.from_ok(_selenium_text_of(value))


def _host_selenium_set_storage(handle, area, key, value):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key):
        return _selenium_error("invalid", "the storage key is empty")
    try:
        driver.execute_script(
            f"window.{_selenium_storage_area(area)}.setItem(arguments[0], arguments[1]);",
            str(key),
            str(value),
        )
    except Exception as error:
        return _selenium_error("element", f"storage: {error}")
    return _Result.from_ok(None)


def _host_selenium_remove_storage(handle, area, key):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key):
        return _selenium_error("invalid", "the storage key is empty")
    try:
        driver.execute_script(
            f"window.{_selenium_storage_area(area)}.removeItem(arguments[0]);", str(key)
        )
    except Exception as error:
        return _selenium_error("element", f"storage: {error}")
    return _Result.from_ok(None)


def _host_selenium_window_rect(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        rect = driver.get_window_rect()
    except Exception as error:
        return _selenium_error("element", f"window rect: {error}")
    return _Result.from_ok(
        [
            int(rect.get("x", 0)),
            int(rect.get("y", 0)),
            int(rect.get("width", 0)),
            int(rect.get("height", 0)),
        ]
    )


def _host_selenium_set_window_rect(handle, x, y, width, height):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if int(width) <= 0 or int(height) <= 0:
        return _selenium_error("invalid", "window width and height must be positive")
    try:
        driver.set_window_rect(x=int(x), y=int(y), width=int(width), height=int(height))
    except Exception as error:
        return _selenium_error("element", f"set window rect: {error}")
    return _Result.from_ok(None)


def _host_selenium_maximize_window(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.maximize_window()
    except Exception as error:
        return _selenium_error("element", f"maximize window: {error}")
    return _Result.from_ok(None)


def _host_selenium_element_state(element_handle, kind):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        if kind == "displayed":
            return _Result.from_ok(bool(element.is_displayed()))
        if kind == "enabled":
            return _Result.from_ok(bool(element.is_enabled()))
        if kind == "selected":
            return _Result.from_ok(bool(element.is_selected()))
        if kind == "tag":
            return _Result.from_ok(str(element.tag_name))
        if kind == "rect":
            rect = element.rect
            return _Result.from_ok(
                [
                    int(rect.get("x", 0)),
                    int(rect.get("y", 0)),
                    int(rect.get("width", 0)),
                    int(rect.get("height", 0)),
                ]
            )
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"{kind}: {error}")
    return _selenium_error("element", f"unknown element state {kind!r}")


def _host_selenium_element_is_displayed(element_handle):
    return _host_selenium_element_state(element_handle, "displayed")


def _host_selenium_element_is_enabled(element_handle):
    return _host_selenium_element_state(element_handle, "enabled")


def _host_selenium_element_is_selected(element_handle):
    return _host_selenium_element_state(element_handle, "selected")


def _host_selenium_element_tag_name(element_handle):
    return _host_selenium_element_state(element_handle, "tag")


def _host_selenium_element_rect(element_handle):
    return _host_selenium_element_state(element_handle, "rect")


def _host_selenium_actions(element_handle, kind):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        from selenium.webdriver.common.action_chains import ActionChains

        actions = ActionChains(driver)
        if kind == "hover":
            actions.move_to_element(element).perform()
        elif kind == "double":
            actions.double_click(element).perform()
        elif kind == "submit":
            element.submit()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"{kind}: {error}")
    return _Result.from_ok(None)


def _host_selenium_hover(element_handle):
    return _host_selenium_actions(element_handle, "hover")


def _host_selenium_double_click(element_handle):
    return _host_selenium_actions(element_handle, "double")


def _host_selenium_submit(element_handle):
    return _host_selenium_actions(element_handle, "submit")


def _selenium_alert(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return None, _selenium_error(
            "detached", f"no open browser for handle {int(handle)}"
        )
    return driver, None


def _host_selenium_alert_text(handle):
    driver, error = _selenium_alert(handle)
    if error is not None:
        return error
    try:
        return _Result.from_ok(str(driver.switch_to.alert.text))
    except Exception as failure:
        return _selenium_error("element", f"alert: {failure}")


def _host_selenium_alert_accept(handle):
    driver, error = _selenium_alert(handle)
    if error is not None:
        return error
    try:
        driver.switch_to.alert.accept()
    except Exception as failure:
        return _selenium_error("element", f"alert accept: {failure}")
    return _Result.from_ok(None)


def _host_selenium_alert_dismiss(handle):
    driver, error = _selenium_alert(handle)
    if error is not None:
        return error
    try:
        driver.switch_to.alert.dismiss()
    except Exception as failure:
        return _selenium_error("element", f"alert dismiss: {failure}")
    return _Result.from_ok(None)


def _host_selenium_alert_send_keys(handle, text):
    driver, error = _selenium_alert(handle)
    if error is not None:
        return error
    try:
        driver.switch_to.alert.send_keys(str(text))
    except Exception as failure:
        return _selenium_error("element", f"alert send keys: {failure}")
    return _Result.from_ok(None)


def _host_selenium_frame_count(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        count = driver.execute_script(
            "return document.querySelectorAll('iframe,frame').length;"
        )
    except Exception as failure:
        return _selenium_error("element", f"frames: {failure}")
    return _Result.from_ok(int(count))


def _host_selenium_switch_frame(handle, index):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if int(index) < 0:
        return _selenium_error("invalid", "the frame index cannot be negative")
    try:
        record["driver"].switch_to.frame(int(index))
    except Exception as failure:
        return _selenium_error("element", f"switch frame: {failure}")
    record.setdefault("frame_path", []).append(f"i:{int(index)}")
    _selenium_trace(record, f"switch_frame {int(index)}")
    return _Result.from_ok(int(index))


def _host_selenium_switch_frame_by_element(handle, element_handle):
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    driver = owner["driver"]
    if driver is None:
        return _selenium_error(
            "detached", f"no open browser for handle {int(element_handle)}"
        )
    try:
        element = owner["elements"][int(element_handle)]
        index = -1
        with contextlib.suppress(Exception):
            index = int(
                driver.execute_script(
                    "return Array.prototype.indexOf.call(document.querySelectorAll('iframe,frame'), arguments[0]);",
                    element,
                )
            )
        driver.switch_to.frame(element)
        owner.setdefault("frame_path", []).append(f"i:{index}" if index >= 0 else "e:0")
    except Exception as failure:
        return _selenium_error("element", f"switch frame: {failure}")
    return _Result.from_ok(0)


def _host_selenium_default_content(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.switch_to.default_content()
    except Exception as failure:
        return _selenium_error("element", f"default content: {failure}")
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is not None:
        record["frame_path"] = []
    return _Result.from_ok(None)


def _host_selenium_parent_frame(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.switch_to.parent_frame()
    except Exception as failure:
        return _selenium_error("element", f"parent frame: {failure}")
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is not None and record.get("frame_path"):
        record["frame_path"].pop()
    return _Result.from_ok(None)


def _host_selenium_window_handles(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok("\n".join(str(item) for item in driver.window_handles))
    except Exception as failure:
        return _selenium_error("element", f"window handles: {failure}")


def _host_selenium_current_window(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        return _Result.from_ok(str(driver.current_window_handle))
    except Exception as failure:
        return _selenium_error("element", f"current window: {failure}")


def _host_selenium_switch_window(handle, window_handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(window_handle):
        return _selenium_error("invalid", "the window handle is empty")
    try:
        driver.switch_to.window(str(window_handle))
    except Exception as failure:
        return _selenium_error("element", f"switch window: {failure}")
    return _Result.from_ok(None)


def _host_selenium_new_tab(handle, url):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    record = _SELENIUM_BROWSERS.get(int(handle))
    try:
        driver.switch_to.new_window("tab")
        if str(url):
            driver.get(str(url))
        if record is not None:
            _selenium_after_navigation(record)
            _selenium_trace(record, f"new_tab {url}")
        return _Result.from_ok(str(driver.current_window_handle))
    except Exception as failure:
        return _selenium_error("element", f"new tab: {failure}")


def _host_selenium_close_window(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.close()
        if driver.window_handles:
            driver.switch_to.window(driver.window_handles[-1])
    except Exception as failure:
        return _selenium_error("element", f"close window: {failure}")
    return _Result.from_ok(None)


def _selenium_select_imports():
    try:
        from selenium.common.exceptions import (
            NoSuchElementException,
            StaleElementReferenceException,
            TimeoutException,
        )
        from selenium.webdriver.support.ui import Select
    except Exception:
        return None
    return (
        NoSuchElementException,
        StaleElementReferenceException,
        TimeoutException,
        Select,
    )


def _host_selenium_select_action(element_handle, action, value):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    imports = _selenium_select_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    NoSuchElementException, StaleElementReferenceException, _Timeout, Select = imports
    name = str(action).strip().lower()
    try:
        select = Select(element)
        if name == "select_by_visible_text":
            select.select_by_visible_text(str(value))
        elif name == "select_by_value":
            select.select_by_value(str(value))
        elif name == "select_by_index":
            select.select_by_index(int(value))
        elif name == "deselect_by_visible_text":
            select.deselect_by_visible_text(str(value))
        elif name == "deselect_by_value":
            select.deselect_by_value(str(value))
        elif name == "deselect_by_index":
            select.deselect_by_index(int(value))
        elif name == "deselect_all":
            select.deselect_all()
        else:
            return _selenium_error("invalid", f"unknown select action {action!r}")
    except Exception as error:
        if isinstance(error, StaleElementReferenceException) or _selenium_is_stale(
            error
        ):
            return _selenium_error("detached", "the element left the document")
        if isinstance(error, NoSuchElementException):
            return _selenium_error("element", f"no option matches {value!r}")
        return _selenium_error("element", f"{name}: {error}")
    return _Result.from_ok(None)


def _host_selenium_select_options(element_handle, which):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    imports = _selenium_select_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _NoSuch, StaleElementReferenceException, _Timeout, Select = imports
    kind = str(which).strip().lower()
    try:
        select = Select(element)
        if kind in {"all_texts", "selected_texts"}:
            chosen = (
                select.options if kind == "all_texts" else select.all_selected_options
            )
            return _Result.from_ok([str(item.text) for item in chosen])
        if kind in {"all_values", "selected_values"}:
            chosen = (
                select.options if kind == "all_values" else select.all_selected_options
            )
            return _Result.from_ok(
                [str(item.get_attribute("value") or "") for item in chosen]
            )
        return _selenium_error("invalid", f"unknown option list {which!r}")
    except Exception as error:
        if isinstance(error, StaleElementReferenceException) or _selenium_is_stale(
            error
        ):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"select options: {error}")


def _host_selenium_select_is_multiple(element_handle):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    imports = _selenium_select_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _NoSuch, StaleElementReferenceException, _Timeout, Select = imports
    try:
        return _Result.from_ok(bool(Select(element).is_multiple))
    except Exception as error:
        if isinstance(error, StaleElementReferenceException) or _selenium_is_stale(
            error
        ):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"select multiple: {error}")


def _host_selenium_upload(element_handle, path):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    if not str(path).strip():
        return _selenium_error("invalid", "the upload path is empty")
    try:
        element.send_keys(str(path))
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"upload: {error}")
    return _Result.from_ok(None)


def _host_selenium_upload_files(element_handle, paths):
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    cleaned = []
    for item in paths or []:
        text = str(item).strip()
        if not text:
            return _selenium_error("invalid", "an upload path is empty")
        cleaned.append(text)
    if not cleaned:
        return _selenium_error("invalid", "the upload path list is empty")
    try:
        element.send_keys("\n".join(cleaned))
    except Exception as failure:
        if _selenium_is_stale(failure):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"upload: {failure}")
    _selenium_trace(owner, f"upload_files {len(cleaned)}")
    return _Result.from_ok(None)


def _selenium_action_chain(driver):
    from selenium.webdriver.common.action_chains import ActionChains

    return ActionChains(driver)


def _host_selenium_drag_and_drop(source_handle, target_handle):
    source_driver, source = _selenium_element(source_handle)
    if source is None:
        return _selenium_element_error(source_handle)
    target_driver, target = _selenium_element(target_handle)
    if target is None:
        return _selenium_element_error(target_handle)
    if source_driver is not target_driver:
        return _selenium_error(
            "element", "source and target belong to different browsers"
        )
    try:
        _selenium_action_chain(source_driver).drag_and_drop(source, target).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"drag and drop: {error}")
    return _Result.from_ok(None)


def _host_selenium_right_click(element_handle):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        _selenium_action_chain(driver).context_click(element).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"right click: {error}")
    return _Result.from_ok(None)


def _host_selenium_click_and_hold(element_handle):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        _selenium_action_chain(driver).click_and_hold(element).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"click and hold: {error}")
    return _Result.from_ok(None)


def _host_selenium_context_click(element_handle):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        _selenium_action_chain(driver).context_click(element).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"context click: {error}")
    return _Result.from_ok(None)


def _host_selenium_move_to_element(element_handle):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        _selenium_action_chain(driver).move_to_element(element).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"move to: {error}")
    return _Result.from_ok(None)


def _host_selenium_move_by_offset(handle, x, y):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        _selenium_action_chain(driver).move_by_offset(int(x), int(y)).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the mouse left the window")
        return _selenium_error("element", f"move by offset: {error}")
    return _Result.from_ok(None)


def _host_selenium_pause(handle, milliseconds):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        _selenium_action_chain(record["driver"]).pause(
            max(0, int(milliseconds)) / 1000.0
        ).perform()
    except Exception as error:
        return _selenium_error("element", f"pause: {error}")
    return _Result.from_ok(None)


def _selenium_key_value(key):
    text = str(key).strip()
    if not text:
        return text
    try:
        from selenium.webdriver.common.keys import Keys
    except Exception:
        return text
    return getattr(Keys, text.upper(), text)


def _host_selenium_key_down(handle, key):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key).strip():
        return _selenium_error("invalid", "the key is empty")
    try:
        _selenium_action_chain(record["driver"]).key_down(
            _selenium_key_value(key)
        ).perform()
    except Exception as error:
        return _selenium_error("element", f"key down: {error}")
    return _Result.from_ok(None)


def _host_selenium_key_up(handle, key):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key).strip():
        return _selenium_error("invalid", "the key is empty")
    try:
        _selenium_action_chain(record["driver"]).key_up(
            _selenium_key_value(key)
        ).perform()
    except Exception as error:
        return _selenium_error("element", f"key up: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_url(handle, fragment, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(fragment).strip():
        return _selenium_error("invalid", "the url fragment is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(record["driver"], seconds).until(
            EC.url_contains(str(fragment).strip())
        )
    except TimeoutException:
        return _selenium_error(
            "timeout",
            f"the url did not contain {fragment!r} within {int(timeout_ms)} ms",
        )
    except Exception as error:
        return _selenium_error("navigation", f"url wait: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_title(handle, fragment, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(fragment).strip():
        return _selenium_error("invalid", "the title fragment is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(record["driver"], seconds).until(
            EC.title_contains(str(fragment).strip())
        )
    except TimeoutException:
        return _selenium_error(
            "timeout",
            f"the title did not contain {fragment!r} within {int(timeout_ms)} ms",
        )
    except Exception as error:
        return _selenium_error("navigation", f"title wait: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_clickable(element_handle, timeout_ms):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    (
        _Invalid,
        TimeoutException,
        StaleElementReferenceException,
        _By,
        EC,
        WebDriverWait,
    ) = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(element, seconds).until(EC.element_to_be_clickable(element))
    except TimeoutException:
        return _selenium_error(
            "timeout",
            f"the element did not become clickable within {int(timeout_ms)} ms",
        )
    except Exception as error:
        if isinstance(error, StaleElementReferenceException) or _selenium_is_stale(
            error
        ):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"wait clickable: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_stale(element_handle, timeout_ms):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(driver, seconds).until(EC.staleness_of(element))
    except TimeoutException:
        return _selenium_error(
            "timeout",
            f"the element was still present after {int(timeout_ms)} ms",
        )
    except Exception as error:
        if _selenium_is_stale(error):
            return _Result.from_ok(None)
        return _selenium_error("element", f"wait stale: {error}")
    return _Result.from_ok(None)


def _host_selenium_css_value(element_handle, name):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    if not str(name).strip():
        return _selenium_error("invalid", "the css property name is empty")
    try:
        return _Result.from_ok(str(element.value_of_css_property(str(name).strip())))
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"{name}: {error}")


def _host_selenium_get_property(element_handle, name):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    if not str(name).strip():
        return _selenium_error("invalid", "the property name is empty")
    try:
        value = element.get_property(str(name).strip())
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"{name}: {error}")
    if value is None:
        return _selenium_error("element", f"{name} is not a property of this element")
    return _Result.from_ok(_selenium_text_of(value))


def _host_selenium_element_screenshot(element_handle):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        return _Result.from_ok(list(element.screenshot_as_png))
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"screenshot: {error}")


def _host_selenium_wait_css_condition(handle, selector, condition, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(selector).strip()
    if not cleaned:
        return _selenium_error("invalid", "the css selector is empty")
    if int(timeout_ms) <= 0:
        return _selenium_error("invalid", "timeout must be positive milliseconds")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    locator = (By.CSS_SELECTOR, cleaned)
    which = str(condition).strip().lower()
    try:
        if which == "visible":
            element = WebDriverWait(record["driver"], seconds).until(
                EC.visibility_of_element_located(locator)
            )
        elif which == "clickable":
            element = WebDriverWait(record["driver"], seconds).until(
                EC.element_to_be_clickable(locator)
            )
        else:
            return _selenium_error("invalid", f"unknown wait condition {condition!r}")
    except Exception as error:
        return _selenium_find_error(imports, error, cleaned, timeout_ms)
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    return _Result.from_ok(element_handle)


def _host_selenium_wait_any_css(handle, selectors, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    wanted = [item.strip() for item in str(selectors).split("\n") if item.strip()]
    if not wanted:
        return _selenium_error("invalid", "no css selector was given")
    if int(timeout_ms) <= 0:
        return _selenium_error("invalid", "timeout must be positive milliseconds")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0

    def probe(_driver):
        for item in wanted:
            try:
                found = record["driver"].find_elements(By.CSS_SELECTOR, item)
            except Exception:
                found = []
            if found:
                return (item, found[0])
        return False

    try:
        matched, element = WebDriverWait(record["driver"], seconds).until(probe)
    except Exception as error:
        return _selenium_find_error(imports, error, ", ".join(wanted), timeout_ms)
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    return _Result.from_ok(f"{matched}\n{element_handle}")


def _host_selenium_wait_count(handle, selector, expected_count, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(selector).strip()
    if not cleaned:
        return _selenium_error("invalid", "the css selector is empty")
    if int(expected_count) <= 0:
        return _selenium_error("invalid", "the expected count must be positive")
    if int(timeout_ms) <= 0:
        return _selenium_error("invalid", "timeout must be positive milliseconds")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0

    def probe(_driver):
        found = record["driver"].find_elements(By.CSS_SELECTOR, cleaned)
        return found if len(found) >= int(expected_count) else False

    try:
        found = WebDriverWait(record["driver"], seconds).until(probe)
    except Exception as error:
        return _selenium_find_error(imports, error, cleaned, timeout_ms)
    return _Result.from_ok(_selenium_store_elements(record, found))


def _host_selenium_wait_text(element_handle, fragment, timeout_ms):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    wanted = str(fragment).strip()
    if not wanted:
        return _selenium_error("invalid", "the text fragment is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    (
        _Invalid,
        TimeoutException,
        StaleElementReferenceException,
        _By,
        _EC,
        WebDriverWait,
    ) = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(driver, seconds).until(
            lambda _driver: wanted in (element.text or "")
        )
    except TimeoutException:
        return _selenium_error(
            "timeout",
            f"the element text did not contain {fragment!r} within {int(timeout_ms)} ms",
        )
    except Exception as error:
        if isinstance(error, StaleElementReferenceException) or _selenium_is_stale(
            error
        ):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"text wait: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_url_equals(handle, url, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    wanted = str(url).strip()
    if not wanted:
        return _selenium_error("invalid", "the url is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(record["driver"], seconds).until(
            lambda _driver: record["driver"].current_url == wanted
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"the url was not {url!r} within {int(timeout_ms)} ms"
        )
    except Exception as error:
        return _selenium_error("navigation", f"url wait: {error}")
    return _Result.from_ok(None)


def _host_selenium_wait_title_equals(handle, title, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    wanted = str(title).strip()
    if not wanted:
        return _selenium_error("invalid", "the title is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        WebDriverWait(record["driver"], seconds).until(
            lambda _driver: record["driver"].title == wanted
        )
    except TimeoutException:
        return _selenium_error(
            "timeout", f"the title was not {title!r} within {int(timeout_ms)} ms"
        )
    except Exception as error:
        return _selenium_error("navigation", f"title wait: {error}")
    return _Result.from_ok(None)


def _host_selenium_set_timeout(handle, which, milliseconds):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    kind = str(which).strip().lower()
    value = int(milliseconds)
    try:
        if kind == "page_load":
            if value <= 0:
                return _selenium_error(
                    "invalid", "the page load timeout must be positive milliseconds"
                )
            driver.set_page_load_timeout(value / 1000.0)
        elif kind == "script":
            if value <= 0:
                return _selenium_error(
                    "invalid", "the script timeout must be positive milliseconds"
                )
            driver.set_script_timeout(value / 1000.0)
        elif kind == "implicit":
            if value < 0:
                return _selenium_error(
                    "invalid", "the implicit wait cannot be negative"
                )
            driver.implicitly_wait(value / 1000.0)
        else:
            return _selenium_error("invalid", f"unknown timeout {which!r}")
    except Exception as error:
        return _selenium_error("element", f"set timeout: {error}")
    return _Result.from_ok(None)


def _host_selenium_execute_async_js(handle, script, args, timeout_ms):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(script).strip():
        return _selenium_error("invalid", "the script is empty")
    if int(timeout_ms) <= 0:
        return _selenium_error("invalid", "timeout must be positive milliseconds")
    try:
        with contextlib.suppress(Exception):
            driver.set_script_timeout(max(int(timeout_ms), 1) / 1000.0)
        value = driver.execute_async_script(str(script), *[str(item) for item in args])
    except Exception as error:
        return _selenium_error("element", f"script: {error}")
    return _Result.from_ok(_selenium_text_of(value))


def _host_selenium_get_attributes(element_handle):
    driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        lines = driver.execute_script(
            "var out = []; for (var item of arguments[0].attributes) {"
            " out.push(item.name + '\\t' + item.value); } return out;",
            element,
        )
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"attributes: {error}")
    if lines is None:
        lines = []
    return _Result.from_ok("\n".join(str(line) for line in lines))


def _selenium_xpath_literal(text):
    value = str(text)
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    parts = value.split("'")
    joined = ', "\'", '.join(f"'{part}'" for part in parts)
    return f"concat({joined})"


def _host_selenium_find_by_text(handle, text, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(text).strip()
    if not cleaned:
        return _selenium_error("invalid", "the text to find is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    xpath = f"//*[contains(normalize-space(.), {_selenium_xpath_literal(cleaned)}) and not(.//*[contains(normalize-space(.), {_selenium_xpath_literal(cleaned)})])]"
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        element = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_element_located((By.XPATH, xpath))
        )
    except Exception as error:
        return _selenium_find_error(imports, error, cleaned, timeout_ms)
    _selenium_trace(record, f"find_text {cleaned}")
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    return _Result.from_ok(element_handle)


def _host_selenium_find_all_by_text(handle, text, timeout_ms):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(text).strip()
    if not cleaned:
        return _selenium_error("invalid", "the text to find is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    xpath = f"//*[contains(normalize-space(.), {_selenium_xpath_literal(cleaned)}) and not(.//*[contains(normalize-space(.), {_selenium_xpath_literal(cleaned)})])]"
    seconds = max(int(timeout_ms), 1) / 1000.0
    try:
        elements = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_all_elements_located((By.XPATH, xpath))
        )
    except Exception as error:
        return _selenium_find_error(imports, error, cleaned, timeout_ms)
    return _Result.from_ok(_selenium_store_elements(record, elements))


def _host_selenium_drag_and_drop_offset(source_handle, x, y):
    driver, source = _selenium_element(source_handle)
    if source is None:
        return _selenium_element_error(source_handle)
    try:
        _selenium_action_chain(driver).drag_and_drop_by_offset(
            source, int(x), int(y)
        ).perform()
    except Exception as error:
        if _selenium_is_stale(error):
            return _selenium_error("detached", "the element left the document")
        return _selenium_error("element", f"drag and drop: {error}")
    return _Result.from_ok(None)


def _host_selenium_screenshot_to_file(handle, path):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the screenshot path is empty")
    try:
        saved = driver.save_screenshot(cleaned)
    except Exception as error:
        return _selenium_error("element", f"screenshot: {error}")
    if not saved:
        return _selenium_error(
            "element", f"the screenshot was not written to {cleaned!r}"
        )
    return _Result.from_ok(None)


def _host_selenium_print_pdf(handle, path):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the pdf path is empty")
    try:
        encoded = driver.print_page()
    except Exception as error:
        return _selenium_error("unsupported", f"print to pdf: {error}")
    if not isinstance(encoded, str):
        return _selenium_error("unsupported", "this browser cannot print a page to pdf")
    try:
        import base64
        from pathlib import Path as _SeleniumPath

        _SeleniumPath(cleaned).write_bytes(base64.b64decode(encoded))
    except Exception as error:
        return _selenium_error("element", f"write pdf: {error}")
    return _Result.from_ok(None)


def _host_selenium_set_download_dir(handle, path):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the download directory is empty")
    if record.get("kind") not in {"chrome", "edge"}:
        return _selenium_error(
            "unsupported",
            f"changing the download directory at runtime is not supported for {record.get('kind')!r}",
        )
    try:
        record["driver"].execute_cdp_cmd(
            "Page.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": cleaned},
        )
    except Exception as error:
        return _selenium_error("unsupported", f"set download dir: {error}")
    record["download_dir"] = cleaned
    return _Result.from_ok(None)


def _host_selenium_element_is_stale(element_handle):
    _driver, element = _selenium_element(element_handle)
    if element is None:
        return _selenium_element_error(element_handle)
    try:
        _ = element.tag_name
    except Exception as error:
        if _selenium_is_stale(error):
            return _Result.from_ok(True)
        return _selenium_error("element", f"stale check: {error}")
    return _Result.from_ok(False)


def _host_selenium_alert_present(handle):
    driver, error = _selenium_alert(handle)
    if error is not None:
        return error
    try:
        from selenium.common.exceptions import NoAlertPresentException
    except Exception:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    try:
        _ = driver.switch_to.alert
    except NoAlertPresentException:
        return _Result.from_ok(False)
    except Exception as failure:
        return _selenium_error("element", f"alert: {failure}")
    return _Result.from_ok(True)


def _host_selenium_capabilities_detailed(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        caps = driver.capabilities or {}
    except Exception as error:
        return _selenium_error("element", f"capabilities: {error}")
    lines = []
    for key in sorted(caps.keys()):
        lines.append(f"{key}\t{caps[key]}")
    return _Result.from_ok("\n".join(lines))


# -- new seams for expanded selenium API ----------------------------------


def _host_selenium_screenshot_base64(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        import base64

        data = driver.get_screenshot_as_png()
        return _Result.from_ok(base64.b64encode(data).decode("ascii"))
    except Exception as error:
        return _selenium_error("element", f"screenshot: {error}")


def _host_selenium_get_pdf(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        data = (
            driver.print_page_as_pdf() if hasattr(driver, "print_page_as_pdf") else None
        )
        if data is None:
            # Fall back to the CDP-backed print.
            data = (
                driver.execute_cdp_cmd("Page.printToPDF", {})
                if hasattr(driver, "execute_cdp_cmd")
                else None
            )
        if isinstance(data, dict):
            import base64

            data = base64.b64decode(data.get("data", ""))
        if data is None:
            return _selenium_error(
                "unsupported", "pdf export is not supported by this driver"
            )
        return _Result.from_ok(list(data))
    except Exception as error:
        return _selenium_error("element", f"pdf: {error}")


def _host_selenium_log_types(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        types = getattr(driver, "log_types", None)
        if types is None:
            return _Result.from_ok([])
        return _Result.from_ok([str(item) for item in types])
    except Exception as error:
        return _selenium_error("element", f"log types: {error}")


def _host_selenium_get_log(handle, log_type):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        entries = driver.get_log(str(log_type))
        lines = []
        for entry in entries or []:
            if isinstance(entry, dict):
                level = entry.get("level", "")
                message = entry.get("message", "")
                lines.append(f"{level}\t{message}")
            else:
                lines.append(str(entry))
        return _Result.from_ok(lines)
    except Exception as error:
        text = str(error).lower()
        if (
            "unknown log type" in text
            or "not supported" in text
            or "unsupported" in text
            or "invalid argument" in text
            or "no such log" in text
        ):
            return _selenium_error(
                "unsupported",
                f"log type {log_type!r} is not available on this browser: {error}",
            )
        return _selenium_error("element", f"log: {error}")


def _host_selenium_clear_console_log(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        # Draining the log is the only portable "clear".
        driver.get_log("browser")
    except Exception as error:
        _ = error
    return _Result.from_ok(None)


def _host_selenium_network_conditions(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        conditions = getattr(driver, "network_conditions", None)
        if not isinstance(conditions, dict):
            return _Result.from_ok([])
        return _Result.from_ok(
            [
                str(conditions.get("offline", False)).lower(),
                str(conditions.get("latency", 0)),
                str(conditions.get("download_throughput", 0)),
                str(conditions.get("upload_throughput", 0)),
            ]
        )
    except Exception as error:
        return _selenium_error("element", f"network conditions: {error}")


def _host_selenium_set_network_conditions(handle, offline, latency, download, upload):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.set_network_conditions(
            offline=bool(offline),
            latency=int(latency),
            download_throughput=int(download),
            upload_throughput=int(upload),
        )
    except Exception as error:
        return _selenium_error("unsupported", f"network conditions: {error}")
    return _Result.from_ok(None)


def _host_selenium_storage_keys(handle, area):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        keys = driver.execute_script(
            f"return Object.keys(window.{_selenium_storage_area(area)});"
        )
        return _Result.from_ok([str(item) for item in (keys or [])])
    except Exception as error:
        return _selenium_error("element", f"storage keys: {error}")


def _host_selenium_clear_storage(handle, area):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        driver.execute_script(f"window.{_selenium_storage_area(area)}.clear();")
    except Exception as error:
        return _selenium_error("element", f"storage clear: {error}")
    return _Result.from_ok(None)


def _host_selenium_storage_contains(handle, area, key):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(key):
        return _selenium_error("invalid", "the storage key is empty")
    try:
        present = driver.execute_script(
            f"return window.{_selenium_storage_area(area)}.getItem(arguments[0]) !== null;",
            str(key),
        )
        return _Result.from_ok(bool(present))
    except Exception as error:
        return _selenium_error("element", f"storage contains: {error}")


def _host_selenium_storage_size(handle, area):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        size = driver.execute_script(
            f"return window.{_selenium_storage_area(area)}.length;"
        )
        return _Result.from_ok(int(size or 0))
    except Exception as error:
        return _selenium_error("element", f"storage size: {error}")


def _host_selenium_storage_all(handle, area):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        result = driver.execute_script(
            f"var s=window.{_selenium_storage_area(area)};var r=[];"
            "for(var i=0;i<s.length;i++){var k=s.key(i);r.push(k+'\\t'+s.getItem(k));}return r;"
        )
        return _Result.from_ok([str(item) for item in (result or [])])
    except Exception as error:
        return _selenium_error("element", f"storage all: {error}")


def _host_selenium_active_element(handle):
    driver = _selenium_driver(handle)
    if driver is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        element = driver.switch_to.active_element
        record = _SELENIUM_BROWSERS.get(int(handle))
        _SELENIUM_NEXT_HANDLE[0] += 1
        eh = _SELENIUM_NEXT_HANDLE[0]
        record["elements"][eh] = element
        return _Result.from_ok(eh)
    except Exception as error:
        return _selenium_error("element", f"active element: {error}")


def _host_selenium_shadow_root(handle, element_handle):
    # Returns the first shadow root child as an element handle.
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    driver = owner["driver"]
    if driver is None:
        return _selenium_error(
            "detached", f"no open browser for handle {int(element_handle)}"
        )
    try:
        element = driver.execute_script(
            "return arguments[0].shadowRoot;", _selenium_element(element_handle)[1]
        )
        if element is None:
            return _selenium_error("element", "no shadow root")
        record = owner
        _SELENIUM_NEXT_HANDLE[0] += 1
        eh = _SELENIUM_NEXT_HANDLE[0]
        record["elements"][eh] = element
        return _Result.from_ok(eh)
    except Exception as error:
        return _selenium_error("element", f"shadow root: {error}")


def _host_selenium_shadow_root_all(handle, element_handle):
    owner = _selenium_browser_owning(element_handle)
    if owner is None:
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    driver = owner["driver"]
    if driver is None:
        return _selenium_error(
            "detached", f"no open browser for handle {int(element_handle)}"
        )
    try:
        elements = driver.execute_script(
            "return arguments[0].shadowRoot ? Array.from(arguments[0].shadowRoot.children) : [];",
            _selenium_element(element_handle)[1],
        )
        record = owner
        handles = _selenium_store_elements(record, elements or [])
        return _Result.from_ok(handles)
    except Exception as error:
        return _selenium_error("element", f"shadow root: {error}")


def _selenium_typed_args(args_json):
    import json

    raw = str(args_json or "").strip()
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except Exception:
        raise ValueError("the script arguments are not valid JSON")
    if not isinstance(value, list):
        raise TypeError("the script arguments must be a JSON array")
    return value


def _host_selenium_execute_js_element(element_handle, script, args):
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    if not str(script).strip():
        return _selenium_error("invalid", "the script is empty")
    _selenium_trace(owner, f"js_element {str(script)[:60]}")
    try:
        result = owner["driver"].execute_script(
            str(script), element, *[str(arg) for arg in args]
        )
    except Exception as failure:
        return _selenium_action_error(failure, "the script failed")
    return _Result.from_ok(_selenium_text_of(result))


def _host_selenium_execute_js_typed(handle, script, args_json):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    if not str(script).strip():
        return _selenium_error("invalid", "the script is empty")
    try:
        typed = _selenium_typed_args(args_json)
    except (ValueError, TypeError) as failure:
        return _selenium_error("invalid", str(failure))
    _selenium_trace(record, f"js_typed {str(script)[:60]}")
    try:
        result = record["driver"].execute_script(str(script), *typed)
    except Exception as failure:
        return _selenium_action_error(failure, "the script failed")
    return _Result.from_ok(_selenium_text_of(result))


def _host_selenium_execute_js_element_typed(element_handle, script, args_json):
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    if not str(script).strip():
        return _selenium_error("invalid", "the script is empty")
    try:
        typed = _selenium_typed_args(args_json)
    except (ValueError, TypeError) as failure:
        return _selenium_error("invalid", str(failure))
    _selenium_trace(owner, f"js_element_typed {str(script)[:60]}")
    try:
        result = owner["driver"].execute_script(str(script), element, *typed)
    except Exception as failure:
        return _selenium_action_error(failure, "the script failed")
    return _Result.from_ok(_selenium_text_of(result))


def _selenium_find_text_mode(handle, text, timeout_ms, all_elements, exact):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(text).strip()
    if not cleaned:
        return _selenium_error("invalid", "the text to find is empty")
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _Timeout, _Stale, By, EC, WebDriverWait = imports
    literal = _selenium_xpath_literal(cleaned)
    if exact:
        condition = f"normalize-space(.) = {literal}"
    else:
        condition = f"contains(normalize-space(.), {literal})"
    if exact:
        xpath = f"//*[{condition} and not(.//*[normalize-space(.) = {literal}])]"
    else:
        xpath = (
            f"//*[{condition} and not(.//*[contains(normalize-space(.), {literal})])]"
        )
    seconds = max(int(timeout_ms), 1) / 1000.0
    if all_elements:
        try:
            elements = WebDriverWait(record["driver"], seconds).until(
                EC.presence_of_all_elements_located((By.XPATH, xpath))
            )
        except Exception as error:
            return _selenium_find_error(imports, error, cleaned, timeout_ms)
        return _Result.from_ok(_selenium_store_elements(record, elements))
    try:
        element = WebDriverWait(record["driver"], seconds).until(
            EC.presence_of_element_located((By.XPATH, xpath))
        )
    except Exception as error:
        return _selenium_find_error(imports, error, cleaned, timeout_ms)
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = element
    _selenium_trace(record, f"find_text_exact {cleaned}")
    return _Result.from_ok(element_handle)


def _host_selenium_find_by_text_exact(handle, text, timeout_ms):
    return _selenium_find_text_mode(handle, text, timeout_ms, False, True)


def _host_selenium_find_all_by_text_exact(handle, text, timeout_ms):
    return _selenium_find_text_mode(handle, text, timeout_ms, True, True)


_SELENIUM_TEXT_REGEX_SCRIPT = r"""
var re = new RegExp(arguments[0]);
var all = arguments[1];
var nodes = document.querySelectorAll('*');
var out = [];
for (var i=0;i<nodes.length;i++){
  var el=nodes[i];
  var tag=(el.tagName||'').toLowerCase();
  if(tag==='script'||tag==='style'||tag==='noscript') continue;
  var text=(el.innerText||el.textContent||'').replace(/\s+/g,' ').trim();
  if(!text || !re.test(text)) continue;
  var child=false;
  for(var c=0;c<el.children.length;c++){
    var ce=el.children[c];
    var ct=(ce.innerText||ce.textContent||'').replace(/\s+/g,' ').trim();
    if(ct && re.test(ct)){ child=true; break; }
  }
  if(!child) out.push(el);
}
return all ? out : (out[0]||null);
"""


def _selenium_find_text_regex(handle, pattern, timeout_ms, all_elements):
    import re as _re

    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(pattern).strip()
    if not cleaned:
        return _selenium_error("invalid", "the text pattern is empty")
    try:
        _re.compile(cleaned)
    except _re.error as failure:
        return _selenium_error(
            "invalid", f"{pattern!r} is not a valid regular expression: {failure}"
        )
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, TimeoutException, _Stale, _By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0

    def probe(driver):
        result = driver.execute_script(
            _SELENIUM_TEXT_REGEX_SCRIPT, cleaned, bool(all_elements)
        )
        if all_elements:
            return result or False
        return result if result else False

    try:
        found = WebDriverWait(record["driver"], seconds).until(probe)
    except TimeoutException:
        return _selenium_error(
            "timeout", f"no element matched {pattern!r} within {int(timeout_ms)} ms"
        )
    except Exception as error:
        return _selenium_error("element", f"{pattern}: {error}")
    if all_elements:
        return _Result.from_ok(_selenium_store_elements(record, found))
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    record["elements"][element_handle] = found
    _selenium_trace(record, f"find_text_matches {cleaned}")
    return _Result.from_ok(element_handle)


def _host_selenium_find_by_text_matches(handle, pattern, timeout_ms):
    return _selenium_find_text_regex(handle, pattern, timeout_ms, False)


def _host_selenium_find_all_by_text_matches(handle, pattern, timeout_ms):
    return _selenium_find_text_regex(handle, pattern, timeout_ms, True)


_SELENIUM_TEXT_REGEX_IN_SCRIPT = r"""
var root = arguments[0];
var re = new RegExp(arguments[1]);
var all = arguments[2];
var nodes = root.querySelectorAll('*');
var out = [];
for (var i=0;i<nodes.length;i++){
  var el=nodes[i];
  var tag=(el.tagName||'').toLowerCase();
  if(tag==='script'||tag==='style'||tag==='noscript') continue;
  var text=(el.innerText||el.textContent||'').replace(/\s+/g,' ').trim();
  if(!text || !re.test(text)) continue;
  var child=false;
  for(var c=0;c<el.children.length;c++){
    var ce=el.children[c];
    var ct=(ce.innerText||ce.textContent||'').replace(/\s+/g,' ').trim();
    if(ct && re.test(ct)){ child=true; break; }
  }
  if(!child) out.push(el);
}
return all ? out : (out[0]||null);
"""


def _selenium_find_text_regex_in(element_handle, pattern, timeout_ms, all_elements):
    import re as _re

    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    cleaned = str(pattern).strip()
    if not cleaned:
        return _selenium_error("invalid", "the text pattern is empty")
    try:
        _re.compile(cleaned)
    except _re.error as failure:
        return _selenium_error(
            "invalid", f"{pattern!r} is not a valid regular expression: {failure}"
        )
    imports = _selenium_wait_imports()
    if imports is None:
        return _selenium_error("not-installed", "selenium is unusable: import failed")
    _Invalid, _TimeoutException, _Stale, _By, _EC, WebDriverWait = imports
    seconds = max(int(timeout_ms), 1) / 1000.0
    driver = owner["driver"]

    def probe(_driver):
        result = driver.execute_script(
            _SELENIUM_TEXT_REGEX_IN_SCRIPT, element, cleaned, bool(all_elements)
        )
        if all_elements:
            return result or False
        return result if result else False

    try:
        found = WebDriverWait(driver, seconds).until(probe)
    except Exception as failure:
        return _selenium_find_error(imports, failure, cleaned, timeout_ms)
    if all_elements:
        return _Result.from_ok(_selenium_store_elements(owner, found))
    _SELENIUM_NEXT_HANDLE[0] += 1
    element_handle = _SELENIUM_NEXT_HANDLE[0]
    owner["elements"][element_handle] = found
    _selenium_trace(owner, f"find_text_matches_in {cleaned}")
    return _Result.from_ok(element_handle)


def _host_selenium_find_by_text_matches_in(element_handle, pattern, timeout_ms):
    return _selenium_find_text_regex_in(element_handle, pattern, timeout_ms, False)


def _host_selenium_find_all_by_text_matches_in(element_handle, pattern, timeout_ms):
    return _selenium_find_text_regex_in(element_handle, pattern, timeout_ms, True)


_SELENIUM_ACTIONABILITY_SCRIPT = r"""
var el = arguments[0];
var style = window.getComputedStyle(el);
var r = el.getBoundingClientRect();
var vw = window.innerWidth || document.documentElement.clientWidth || 0;
var vh = window.innerHeight || document.documentElement.clientHeight || 0;
var visible = style.display !== 'none' && style.visibility !== 'hidden'
  && r.width > 0 && r.height > 0
  && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
var in_viewport = r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw;
var enabled = !el.disabled && el.getAttribute('aria-disabled') !== 'true';
var covering = '';
var covered = false;
var reason = '';
if (visible && in_viewport) {
  var cx = r.left + r.width / 2;
  var cy = r.top + r.height / 2;
  if (cx >= 0 && cy >= 0 && cx < vw && cy < vh) {
    var top = document.elementFromPoint(cx, cy);
    if (top && top !== el && !el.contains(top) && !top.contains(el)) {
      covered = true;
      covering = (top.tagName || '').toLowerCase();
      if (top.id) covering += '#' + top.id;
      else if (top.className && typeof top.className === 'string') {
        var cls = top.className.trim().split(/\s+/);
        if (cls.length && cls[0]) covering += '.' + cls[0];
      }
    }
  }
}
if (!visible) reason = 'not visible';
else if (!in_viewport) reason = 'outside the viewport';
else if (!enabled) reason = 'disabled';
else if (covered) reason = 'covered by ' + covering;
return [visible ? 'true' : 'false', in_viewport ? 'true' : 'false',
  enabled ? 'true' : 'false', covered ? 'true' : 'false', covering, reason].join('\t');
"""


def _host_selenium_actionability(element_handle):
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    try:
        text = owner["driver"].execute_script(_SELENIUM_ACTIONABILITY_SCRIPT, element)
    except Exception as failure:
        return _selenium_action_error(failure, "actionability")
    return _Result.from_ok(str(text or ""))


def _host_selenium_list_dir(handle, path):
    import os

    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the directory is empty")
    try:
        names = sorted(os.listdir(cleaned))
    except Exception as failure:
        return _selenium_error("element", f"list directory: {failure}")
    return _Result.from_ok(names)


def _host_selenium_a11y_value(element_handle, which):
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    script = (
        _SELENIUM_A11Y_SCRIPT
        + "\nreturn arguments[1]==='role' ? polyRole(arguments[0]) : polyName(arguments[0]);"
    )
    try:
        value = owner["driver"].execute_script(script, element, str(which))
    except Exception as failure:
        return _selenium_action_error(failure, "accessibility")
    return _Result.from_ok(str(value or ""))


def _host_selenium_accessible_name(element_handle):
    return _host_selenium_a11y_value(element_handle, "name")


def _host_selenium_aria_role(element_handle):
    return _host_selenium_a11y_value(element_handle, "role")


_SELENIUM_ARIA_SNAPSHOT_SCRIPT = (
    _SELENIUM_A11Y_SCRIPT
    + r"""
var out = [];
function walk(root, depth){
  var els = root.querySelectorAll ? root.querySelectorAll('*') : [];
  for (var i=0;i<els.length;i++){
    var el = els[i];
    var tag = (el.tagName||'').toLowerCase();
    if(tag==='script'||tag==='style'||tag==='noscript') continue;
    var role = polyRole(el);
    var name = polyName(el);
    var text = el.children.length ? '' : polyNorm(el.textContent);
    if(text.length > 120) text = text.slice(0,120);
    if(role || name || text){
      var line = '- ' + (role || 'generic');
      if(name) line += ' "' + name + '"';
      else if(text) line += ' ' + text;
      out.push(line);
    }
    if(el.shadowRoot) walk(el.shadowRoot, depth+1);
    if(tag==='iframe'){ try{ if(el.contentDocument) walk(el.contentDocument, depth+1); }catch(e){} }
  }
}
walk(document, 0);
return JSON.stringify(out);
"""
)


def _host_selenium_aria_snapshot(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    try:
        text = record["driver"].execute_script(_SELENIUM_ARIA_SNAPSHOT_SCRIPT)
        if isinstance(text, str):
            return _Result.from_ok(text)
        import json

        return _Result.from_ok(json.dumps(text))
    except Exception as failure:
        return _selenium_error("element", f"aria snapshot: {failure}")


def _host_selenium_release(element_handle):
    owner = _selenium_browser_owning(element_handle)
    if owner is None or int(element_handle) not in owner.get("elements", {}):
        return _selenium_error(
            "detached", f"no open element for handle {int(element_handle)}"
        )
    owner["elements"].pop(int(element_handle), None)
    return _Result.from_ok(None)


def _host_selenium_release_all(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    record["elements"] = {}
    _selenium_trace(record, "release_all")
    return _Result.from_ok(None)


def _host_selenium_click_and_wait_navigation(element_handle, timeout_ms):
    import time as _time

    if int(timeout_ms) <= 0:
        return _selenium_error("invalid", "the timeout must be positive")
    owner, element, error = _selenium_element_or_error(element_handle)
    if error is not None:
        return error
    driver = owner["driver"]
    try:
        old_url = str(driver.current_url)
    except Exception:
        old_url = ""
    _selenium_trace(owner, "click_and_wait_navigation")
    try:
        element.click()
    except Exception as failure:
        return _selenium_action_error(failure, "click", intercepted=True)
    deadline = _time.monotonic() + int(timeout_ms) / 1000.0
    while _time.monotonic() < deadline:
        try:
            url = str(driver.current_url)
        except Exception:
            url = old_url
        if url != old_url:
            with contextlib.suppress(Exception):
                if driver.execute_script("return document.readyState") == "complete":
                    _selenium_after_navigation(owner)
                    return _Result.from_ok(None)
        _time.sleep(0.05)
    return _selenium_error(
        "timeout",
        f"the url did not change from {old_url!r} within {int(timeout_ms)} ms",
    )


def _host_selenium_write_private(path, text):
    import os
    from pathlib import Path

    cleaned = str(path).strip()
    if not cleaned:
        return _selenium_error("invalid", "the path is empty")
    try:
        target = Path(cleaned)
        target.write_text(str(text), encoding="utf-8")
        with contextlib.suppress(Exception):
            os.chmod(cleaned, 0o600)
    except Exception as failure:
        return _selenium_error("element", f"write private file: {failure}")
    return _Result.from_ok(None)


def _host_selenium_frame_depth(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    return _Result.from_ok(len(record.get("frame_path", [])))


def _host_selenium_frame_path(handle):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    return _Result.from_ok("\n".join(record.get("frame_path", [])))


def _host_selenium_switch_frame_name(handle, name):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = str(name).strip()
    if not cleaned:
        return _selenium_error("invalid", "the frame name is empty")
    try:
        record["driver"].switch_to.frame(cleaned)
    except Exception as failure:
        return _selenium_error("element", f"switch frame: {failure}")
    record.setdefault("frame_path", []).append("n:" + cleaned)
    _selenium_trace(record, f"switch_frame_name {cleaned}")
    return _Result.from_ok(len(record.get("frame_path", [])))


def _host_selenium_restore_frame_path(handle, path):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    segments = [part.strip() for part in str(path).split("\n") if part.strip()]
    for part in segments:
        if part.startswith("i:"):
            try:
                if int(part[2:]) < 0:
                    raise ValueError
            except ValueError:
                return _selenium_error(
                    "invalid", f"the frame path is invalid: {part!r}"
                )
        elif part.startswith("n:"):
            if not part[2:]:
                return _selenium_error(
                    "invalid", f"the frame path is invalid: {part!r}"
                )
        else:
            return _selenium_error("invalid", f"the frame path is invalid: {part!r}")
    driver = record["driver"]
    try:
        driver.switch_to.default_content()
    except Exception as failure:
        return _selenium_error("element", f"restore frame path: {failure}")
    record["frame_path"] = []
    for part in segments:
        try:
            if part.startswith("i:"):
                driver.switch_to.frame(int(part[2:]))
            else:
                driver.switch_to.frame(part[2:])
        except Exception as failure:
            return _selenium_error("element", f"restore frame path: {failure}")
        record["frame_path"].append(part)
    _selenium_trace(record, "restore_frame_path " + str(len(segments)))
    return _Result.from_ok(len(record["frame_path"]))


def _host_selenium_recent_actions(handle, limit):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    lines = list(record.get("trace", []))
    if int(limit) > 0:
        lines = lines[-int(limit) :]
    return _Result.from_ok(lines)


def _host_selenium_block_urls(handle, patterns):
    record = _SELENIUM_BROWSERS.get(int(handle))
    if record is None:
        return _selenium_error("detached", f"no open browser for handle {int(handle)}")
    cleaned = [str(item).strip() for item in patterns or [] if str(item).strip()]
    if not cleaned:
        return _selenium_error("invalid", "the url pattern list is empty")
    if record.get("kind") not in {"chrome", "edge"}:
        return _selenium_error(
            "unsupported",
            f"blocking urls is not supported for {record.get('kind')!r}",
        )
    try:
        driver = record["driver"]
        driver.execute_cdp_cmd("Network.enable", {})
        driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": cleaned})
    except Exception as failure:
        return _selenium_error("unsupported", f"block urls: {failure}")
    record["blocked_urls"] = list(cleaned)
    _selenium_trace(record, f"block_urls {len(cleaned)}")
    return _Result.from_ok(None)


_selenium_expansion = {
    "__selenium_wait_css_condition": _host_selenium_wait_css_condition,
    "__selenium_wait_any_css": _host_selenium_wait_any_css,
    "__selenium_wait_count": _host_selenium_wait_count,
    "__selenium_wait_text": _host_selenium_wait_text,
    "__selenium_wait_url_equals": _host_selenium_wait_url_equals,
    "__selenium_wait_title_equals": _host_selenium_wait_title_equals,
    "__selenium_set_timeout": _host_selenium_set_timeout,
    "__selenium_execute_async_js": _host_selenium_execute_async_js,
    "__selenium_get_attributes": _host_selenium_get_attributes,
    "__selenium_find_by_text": _host_selenium_find_by_text,
    "__selenium_find_all_by_text": _host_selenium_find_all_by_text,
    "__selenium_drag_and_drop_offset": _host_selenium_drag_and_drop_offset,
    "__selenium_screenshot_to_file": _host_selenium_screenshot_to_file,
    "__selenium_print_pdf": _host_selenium_print_pdf,
    "__selenium_set_download_dir": _host_selenium_set_download_dir,
    "__selenium_element_is_stale": _host_selenium_element_is_stale,
    "__selenium_alert_present": _host_selenium_alert_present,
    "__selenium_capabilities_detailed": _host_selenium_capabilities_detailed,
    "__selenium_select": _host_selenium_select_action,
    "__selenium_select_options": _host_selenium_select_options,
    "__selenium_select_is_multiple": _host_selenium_select_is_multiple,
    "__selenium_upload": _host_selenium_upload,
    "__selenium_drag_and_drop": _host_selenium_drag_and_drop,
    "__selenium_right_click": _host_selenium_right_click,
    "__selenium_click_and_hold": _host_selenium_click_and_hold,
    "__selenium_context_click": _host_selenium_context_click,
    "__selenium_move_to_element": _host_selenium_move_to_element,
    "__selenium_move_by_offset": _host_selenium_move_by_offset,
    "__selenium_pause": _host_selenium_pause,
    "__selenium_key_down": _host_selenium_key_down,
    "__selenium_key_up": _host_selenium_key_up,
    "__selenium_wait_url": _host_selenium_wait_url,
    "__selenium_wait_title": _host_selenium_wait_title,
    "__selenium_wait_clickable": _host_selenium_wait_clickable,
    "__selenium_wait_stale": _host_selenium_wait_stale,
    "__selenium_css_value": _host_selenium_css_value,
    "__selenium_get_property": _host_selenium_get_property,
    "__selenium_element_screenshot": _host_selenium_element_screenshot,
    "__selenium_add_cookie_full": _host_selenium_add_cookie_full,
    "__selenium_find": _host_selenium_find,
    "__selenium_find_all": _host_selenium_find_all,
    "__selenium_find_in": _host_selenium_find_in,
    "__selenium_find_all_in": _host_selenium_find_all_in,
    "__selenium_capabilities": _host_selenium_capabilities,
    "__selenium_get_cookies": _host_selenium_get_cookies,
    "__selenium_add_cookie": _host_selenium_add_cookie,
    "__selenium_delete_cookie": _host_selenium_delete_cookie,
    "__selenium_delete_all_cookies": _host_selenium_delete_all_cookies,
    "__selenium_get_storage": _host_selenium_get_storage,
    "__selenium_set_storage": _host_selenium_set_storage,
    "__selenium_remove_storage": _host_selenium_remove_storage,
    "__selenium_window_rect": _host_selenium_window_rect,
    "__selenium_set_window_rect": _host_selenium_set_window_rect,
    "__selenium_maximize_window": _host_selenium_maximize_window,
    "__selenium_element_is_displayed": _host_selenium_element_is_displayed,
    "__selenium_element_is_enabled": _host_selenium_element_is_enabled,
    "__selenium_element_is_selected": _host_selenium_element_is_selected,
    "__selenium_element_tag_name": _host_selenium_element_tag_name,
    "__selenium_element_rect": _host_selenium_element_rect,
    "__selenium_hover": _host_selenium_hover,
    "__selenium_double_click": _host_selenium_double_click,
    "__selenium_submit": _host_selenium_submit,
    "__selenium_alert_text": _host_selenium_alert_text,
    "__selenium_alert_accept": _host_selenium_alert_accept,
    "__selenium_alert_dismiss": _host_selenium_alert_dismiss,
    "__selenium_alert_send_keys": _host_selenium_alert_send_keys,
    "__selenium_frame_count": _host_selenium_frame_count,
    "__selenium_switch_frame": _host_selenium_switch_frame,
    "__selenium_switch_frame_by_element": _host_selenium_switch_frame_by_element,
    "__selenium_default_content": _host_selenium_default_content,
    "__selenium_parent_frame": _host_selenium_parent_frame,
    "__selenium_window_handles": _host_selenium_window_handles,
    "__selenium_current_window": _host_selenium_current_window,
    "__selenium_switch_window": _host_selenium_switch_window,
    "__selenium_new_tab": _host_selenium_new_tab,
    "__selenium_close_window": _host_selenium_close_window,
    "__selenium_screenshot_base64": _host_selenium_screenshot_base64,
    "__selenium_get_pdf": _host_selenium_get_pdf,
    "__selenium_log_types": _host_selenium_log_types,
    "__selenium_get_log": _host_selenium_get_log,
    "__selenium_clear_console_log": _host_selenium_clear_console_log,
    "__selenium_network_conditions": _host_selenium_network_conditions,
    "__selenium_set_network_conditions": _host_selenium_set_network_conditions,
    "__selenium_storage_keys": _host_selenium_storage_keys,
    "__selenium_clear_storage": _host_selenium_clear_storage,
    "__selenium_storage_contains": _host_selenium_storage_contains,
    "__selenium_storage_size": _host_selenium_storage_size,
    "__selenium_storage_all": _host_selenium_storage_all,
    "__selenium_active_element": _host_selenium_active_element,
    "__selenium_shadow_root": _host_selenium_shadow_root,
    "__selenium_shadow_root_all": _host_selenium_shadow_root_all,
    "__selenium_is_closed": _host_selenium_is_closed,
    "__selenium_quit_all": _host_selenium_quit_all,
    "__selenium_element_screenshot_to_file": _host_selenium_element_screenshot_to_file,
    "__selenium_execute_cdp": _host_selenium_execute_cdp,
    "__selenium_execute_js_element": _host_selenium_execute_js_element,
    "__selenium_execute_js_typed": _host_selenium_execute_js_typed,
    "__selenium_execute_js_element_typed": _host_selenium_execute_js_element_typed,
    "__selenium_find_by_text_exact": _host_selenium_find_by_text_exact,
    "__selenium_find_all_by_text_exact": _host_selenium_find_all_by_text_exact,
    "__selenium_find_by_text_matches": _host_selenium_find_by_text_matches,
    "__selenium_find_all_by_text_matches": _host_selenium_find_all_by_text_matches,
    "__selenium_accessible_name": _host_selenium_accessible_name,
    "__selenium_aria_role": _host_selenium_aria_role,
    "__selenium_aria_snapshot": _host_selenium_aria_snapshot,
    "__selenium_release": _host_selenium_release,
    "__selenium_release_all": _host_selenium_release_all,
    "__selenium_click_and_wait_navigation": _host_selenium_click_and_wait_navigation,
    "__selenium_add_cookie_same_site": _host_selenium_add_cookie_same_site,
    "__selenium_write_private": _host_selenium_write_private,
    "__selenium_upload_files": _host_selenium_upload_files,
    "__selenium_frame_depth": _host_selenium_frame_depth,
    "__selenium_frame_path": _host_selenium_frame_path,
    "__selenium_restore_frame_path": _host_selenium_restore_frame_path,
    "__selenium_switch_frame_name": _host_selenium_switch_frame_name,
    "__selenium_recent_actions": _host_selenium_recent_actions,
    "__selenium_block_urls": _host_selenium_block_urls,
    "__selenium_actionability": _host_selenium_actionability,
    "__selenium_find_by_text_matches_in": _host_selenium_find_by_text_matches_in,
    "__selenium_find_all_by_text_matches_in": _host_selenium_find_all_by_text_matches_in,
    "__selenium_list_dir": _host_selenium_list_dir,
}
_FS_HOST_FUNCTIONS.update(_selenium_expansion)
