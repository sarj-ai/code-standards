/** @fileoverview no-inherited-table-handler — the documentation and executable examples of `@sarj/no-inherited-table-handler`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_INHERITED_TABLE_HANDLER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not run a handler that an open string finds in a plain object without an own-key check.",
  rationale:
    "A plain object inherits `constructor`, `toString`, `valueOf` and nine other names from `Object.prototype`, and most of them are functions. `HANDLERS[action]` finds them too, so for `\"constructor\"` the check `handler === undefined` passes and `Object(input)` runs: the caller gets its own input back as a success instead of the answer for an unknown action. The type `Record<string, Handler | undefined>` does not show it.",
  remediation:
    "Read only own keys: `const handler = Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined;`. Or parse the key to the closed set of names, such as `z.enum([\"start\", \"stop\"])`, and type the table with that union. Or make the table a `Map`, `new Map(Object.entries({ start, stop }))`, and read it with `HANDLERS.get(action)`; then replace `Object.keys(HANDLERS)` by `[...HANDLERS.keys()]`, because `Object.keys` of a `Map` compiles and is always empty.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Needs type information. Without it, or when the type of the key or of the value does not resolve, the rule reports nothing. A key of type `any`, a type parameter, a branded string (`string & { readonly __brand: \"Id\" }`) and a template with fixed text such as `${kind}:${id}`, also through a local `const`, are not reported.",
    "Reports `TABLE[key]` in a function when `key` is `string`, a union containing `string` (such as `string | number`) or an open-string autocomplete intersection (`\"start\" | (string & {})`) and the value can be called, and is called, returned or passed on. A value that is only compared, rendered as a JSX component or used with `new` is not reported, but a handler or an icon component that is returned or passed as a prop is. `const { [key]: handler } = TABLE` and a variable that gets the value in a later assignment are not followed.",
    "Tables of objects or texts are not reported, although the same read finds an inherited function there: `TOOLS[name].run()` throws and `LABELS[key] ?? key` shows a wrong text.",
    "Tables provably created with a `null` prototype (`Object.create(null)`, including through a local `const` for `null` or wrapped in `Object.assign`, `Object.defineProperty`, `Object.defineProperties`, `Object.freeze`, `Object.preventExtensions` or `Object.seal`, or an object literal with non-computed, non-shorthand `__proto__: null`, directly or through a local `const`) are skipped because they inherit nothing. Other null-prototype tables, such as imported ones or values returned from a helper, are still reported; use a `Map` or an own-key check there.",
    "The origin of the key is only known from its text. The variable of a `for...of` or `for...in` loop and the parameter of a callback for `map`, `filter`, `forEach` and the like count as names that the program chose when the collection is `Object.keys(TABLE)` / `Object.entries(TABLE)` / `Object.getOwnPropertyNames(TABLE)` of the same table (directly, through a local `const`, or chained with key-preserving methods such as `filter`, `slice`, `sort` or `reverse`) or is not named as request data (`body`, `ctx.input`, `request`, etc.): an entry of `names` is not reported, an entry of `body.tools` is. Property reads such as `event.type` or `item.id` are reported when typed as an open `string`.",
    "Not reported when the same function writes `TABLE[key] = ...` before the read, as a cache or a registry does. Compound assignments such as `TABLE[key] ??= ...` and `TABLE[key] ||= ...` are still reported because they keep an inherited function.",
    "A call about the key counts as a check when a positive result is required to reach every read or use of the value (and any intermediate guard variable is never reassigned): `Object.hasOwn(TABLE, key)`, `TABLE.hasOwnProperty(key)`, `Object.prototype.hasOwnProperty.call(TABLE, key)` (each checked against the same table), `NAMES.has(key)`, `NAMES.includes(key)`, `NAMES.indexOf(key) !== -1` (or `>= 0`, `=== 0`, `< 1` exit, etc.) and `isHandler(key)`, as well as a lookup whose non-nullish result is required such as `OWNERS.get(key) !== undefined` or `typeof lookup(key) === \"string\"` / `!== \"undefined\"` (and `!== \"string\"` early exits). Primitive converters (`Boolean`, `String`, `Number`, `BigInt`, `Symbol`, also via `globalThis`), `Reflect.has` (also via `globalThis`), regular-expression calls (`test`, `exec`, `match`, `matchAll`, `search`), mutator calls (`add`, `set`, `delete`, `push`, `unshift`), `.call`/`.apply` on methods other than `hasOwnProperty`, bound/IIFE calls, nullish comparisons on boolean membership calls (`Object.hasOwn(...) != null`), `=== false`/`!== false` checks on optional-chained membership calls (`validator?.has(key) !== false`) or non-membership lookups (`FLAGS.get(key) !== false`), bare `typeof lookup(key)` tests and denylist checks that reject matching keys (such as `if (BLOCKED.has(key)) return`) do not count as checks. However, a positive check against an unrelated set (`SEEN.has(key)`) or a predicate that returns `key in TABLE` still silences the rule. A plain function counts only when the key is its first argument or the table is an argument too: `has(TABLE, key)`.",
    "Other checks are not seen, and the read is reported: `NAMES.some((name) => name === key)`, `key.startsWith(\"/\")`, a key taken from a list with `NAMES.find(...)`, from the match of a regular expression or from a conditional such as `Object.hasOwn(TABLE, name) ? name : \"start\"`, a function that throws for an unknown key, and a check in a calling function. A `key in TABLE` beside the read is not a check, because it also accepts `constructor`.",
    "When the read uses optional chaining (`TABLE?.[key]` or `ctx?.handlers?.[key]`) or a complex table expression (`(a ?? b)[key]`, `getHandlers()[key]`), the message advises binding complex expressions to a local `table` constant first and checking `!= null` before `Object.hasOwn` when optional, because `Object.hasOwn(undefined, key)` throws.",
    "A cast hides the open key: `TABLE[key as keyof typeof TABLE]` is not reported. Check the key instead of casting it.",
    "A key named `pathname` is not reported, because it starts with `/`. Reads at module level, tests, stories, scripts, declaration files and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Object/hasOwn",
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Map#objects_vs._maps",
  ],
  examples: [
    {
      id: "own-handler",
      title: "Only own keys are read",
      outcome: "no-match",
      files: [{
        path: "src/dispatch.ts",
        source: 'type Handler = (input: string) => string;\n\nconst HANDLERS: Readonly<Record<string, Handler | undefined>> = {\n  greet: (input) => `Hello ${input}`,\n};\n\nexport function dispatch(action: string, input: string): string {\n  const handler = Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined;\n  return handler === undefined ? "Unknown action" : handler(input);\n}\n',
      }],
      focusPath: "src/dispatch.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "inherited-handler",
      title: "The action \"constructor\" runs Object(input)",
      outcome: "match",
      files: [{
        path: "src/dispatch.ts",
        source: 'type Handler = (input: string) => string;\n\nconst HANDLERS: Readonly<Record<string, Handler | undefined>> = {\n  greet: (input) => `Hello ${input}`,\n};\n\nexport function dispatch(action: string, input: string): string {\n  const handler = HANDLERS[action];\n  return handler === undefined ? "Unknown action" : handler(input);\n}\n',
      }],
      focusPath: "src/dispatch.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
