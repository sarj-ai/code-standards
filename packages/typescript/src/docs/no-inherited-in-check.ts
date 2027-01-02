/** @fileoverview no-inherited-in-check — the documentation and executable examples of `@sarj/no-inherited-in-check`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_INHERITED_IN_CHECK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use Object.hasOwn instead of the in operator when checking a dynamic string key on a plain object.",
  rationale:
    "The `in` operator walks the prototype chain, so `key in table` returns `true` for `constructor`, `toString`, `valueOf`, `hasOwnProperty` and eight other names inherited from `Object.prototype` even when `table` does not define them. When `key` is an open `string`, a caller-supplied value such as `\"constructor\"` passes the membership test as if it were a stored entry.",
  remediation:
    "Replace `key in table` with `Object.hasOwn(table, key)` (available in ES2022+) to test only own properties. Alternatively, store dynamic entries in a `Map` or `Set` and call `.has(key)`, construct a null-prototype object (`Object.create(null)`), or narrow `key` to a closed union of literal names.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Requires type information and assumes an ES2022+ runtime that provides `Object.hasOwn`. Without type information, or when the key or target type does not resolve, the rule reports nothing.",
    "Skips private-field checks (`#x in obj`), literal keys (`\"foo\" in obj`, `0 in obj`, `` `foo` in obj ``), and template literals or binary `+` string concatenations whose fixed text cannot match any of the twelve `Object.prototype` property names (such as `` `user:${id}` ``, `\"user:\" + id`, `\"user\" + \"_id\"`, or `` `${a}|${b}` ``, including through a local `const`).",
    "Skips `String(arg)` (and `globalThis.String(arg)`), template literals whose every interpolated expression, and `.toString()` calls (0-argument or numeric literal radix 2..16) whose input is typed exclusively as safe primitives (`number`, `bigint`, `boolean`, `symbol`, and for `String`/templates also `null`, `undefined`, or closed string literals outside `Object.prototype`), because those stringifications cannot collide with `Object.prototype` names.",
    "Reports keys whose type admits an open `string`: `string`, `any`, unions containing `string` or `any`, template-literal types whose static text can match `Object.prototype` and that include an open-string span (such as `` `to${string}` ``), `Capitalize<...>` / `Lowercase<...>` / `Uncapitalize<...>` over open strings, generic or indexed-access key types constrained to an open string (`<K extends string>`, `src[idx]`), and open-string autocomplete intersections (`string & {}`, `` `to${string}` & {} ``, `string & { readonly __hint?: never }`). Closed string-literal unions, required-property branded strings (`string & { readonly __brand: ... }`), `Uppercase<string>`, numbers, symbols, and unconstrained generic key type parameters are skipped. Explicit type assertions (`raw as ClosedUnion`) hide open keys and are separately rejected by `typescript/consistent-type-assertions`.",
    "Skips tables provably created with `Object.create(proto)` (except `Object.create(Object.prototype)`), `{ __proto__: proto }` (non-computed, non-shorthand, except `Object.prototype`), `new Proxy(...)`, `Proxy.revocable(...)` (including destructured `{ proxy }` and local helper functions), `Object.setPrototypeOf(target, customProto)`, and `Object.prototype`, unless `Object.setPrototypeOf` or `Reflect.setPrototypeOf` mutates the binding to `Object.prototype`. Imported null-prototype tables are still reported.",
    "Skips checks where the key comes directly from own keys of the same unmodified, stable table binding via `Object.keys(table)`, `Object.entries(table)` (first tuple element), `Object.getOwnPropertyNames(table)`, or `Reflect.ownKeys(table)` in a `for...of` loop or array iteration callback, including key-preserving chains (`filter`, `slice`, `sort`, `reverse`, `toSorted`, `toReversed`). Reassigned tables or member paths, shadowed names, rebound `this` across non-arrow functions, call expressions (`getTable()`), and tables with a `delete` or `Reflect.deleteProperty` earlier in the function or anywhere in a shared enclosing loop are still reported.",
    "Skips unconstrained or non-indexed generic type parameters (`<T>`, `<T extends object>`, `<T extends { label: string }>`), primitives, built-in collections and host/DOM/class types from the default library (including capital-`Object`), arrays and tuples, class instances and constructors, ambient interface+constructor host pairs, callable functions, module namespaces, mapped wrappers or aliases whose properties originate from classes or default-library host types (`Readonly`, `Partial`, `Required`, `Pick`, `Omit`, `Mutable<Box>`), and interfaces declaring non-`Object.prototype` prototype methods (except index-signature maps with only optional methods). Plain object literals (including shorthand methods `{ start() {} }`), `Record<K, V>`, plain interfaces (including companion factory functions), indexed-access/generic index-signature constraints (`<T extends Record<string, V>>`, `<T extends Record<number, V>>`), and index-signature maps with optional methods are reported.",
    "`Reflect.has(table, key)` is intentionally not reported because it is the documented escape hatch for intentional prototype-chain checks. When either side of `in` may have side effects (beyond pure global `String`/`Number`/`Boolean` conversions) or contains an inline `//` comment, the diagnostic advises binding key and table in order before calling `Object.hasOwn`; when `Object` is shadowed in scope, it suggests `globalThis.Object.hasOwn`. Tests, stories, scripts, declaration files, and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Object/hasOwn",
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Map#objects_vs._maps",
  ],
  examples: [
    {
      id: "own-key-check",
      title: "Check own properties with Object.hasOwn",
      outcome: "no-match",
      files: [{
        path: "src/lookup.ts",
        source: "const RATES: Readonly<Record<string, number>> = { standard: 1, express: 2 };\n\nexport function hasRate(tier: string): boolean {\n  return Object.hasOwn(RATES, tier);\n}\n",
      }],
      focusPath: "src/lookup.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "inherited-in-check",
      title: "Dynamic key in check returns true for constructor",
      outcome: "match",
      files: [{
        path: "src/lookup.ts",
        source: "const RATES: Readonly<Record<string, number>> = { standard: 1, express: 2 };\n\nexport function hasRate(tier: string): boolean {\n  return tier in RATES;\n}\n",
      }],
      focusPath: "src/lookup.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
