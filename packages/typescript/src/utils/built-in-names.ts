/** @fileoverview built-in-names — the names of JavaScript's global objects and built-in methods that several rules look for. */

export const ARRAY_MUTATORS: ReadonlySet<string> = new Set(["copyWithin", "fill", "pop", "push", "reverse", "shift", "sort", "splice", "unshift"]);
export const ARRAY_WRITERS: ReadonlySet<string> = new Set(["push", "unshift", "splice", "fill", "copyWithin"]);
export const COLLECTION_MUTATORS: ReadonlySet<string> = new Set(["add", "clear", "copyWithin", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift"]);
export const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["globalThis", "global", "window", "self"]);
export const GLOBAL_PARSERS: ReadonlySet<string> = new Set(["parseInt", "parseFloat", "Number"]);
export const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["globalThis", "window", "self"]);
export const LOG_RECEIVER = /^(?:console|log|logger)$/iu;
export const NON_EXPANDING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "filter", "map", "slice", "toSorted", "toReversed", "sort", "reverse", "with",
]);
export const OBJECT_COLLECTION_METHODS: ReadonlySet<string> = new Set(["keys", "values", "entries"]);
export const ROUNDING_METHODS: ReadonlySet<string> = new Set(["round", "floor", "ceil", "trunc"]);
export const TRIM_METHODS: ReadonlySet<string> = new Set(["trim", "trimStart", "trimEnd"]);
