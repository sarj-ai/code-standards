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
    "Needs type information. Without it, or when the type of the key or of the value does not resolve, the rule reports nothing. A key of type `any`, a type parameter and a template with fixed text such as `${kind}:${id}`, also through a local `const`, are not reported.",
    "Reports `TABLE[key]` in a function when `key` is exactly a `string` and the value can be called, and is called, returned or passed on. A value that is only compared, rendered as a JSX component or used with `new` is not reported, but a handler or an icon component that is returned or passed as a prop is. `const { [key]: handler } = TABLE` and a variable that gets the value in a later assignment are not followed.",
    "Tables of objects or texts are not reported, although the same read finds an inherited function there: `TOOLS[name].run()` throws and `LABELS[key] ?? key` shows a wrong text.",
    "The prototype of the table is not looked up: a table from `Object.create(null)` or with `__proto__: null` is reported, although it inherits nothing. Use a `Map` there.",
    "The origin of the key is only known from its text. A plain property read such as `item.id`, also through a local `const`, counts as a name that the program chose, unless the object is named as request data: `body.action`, `ctx.input.tool`, `request.name`. The same holds for the variable of a `for...of` or `for...in` loop and the parameter of a callback for `map`, `filter`, `forEach` and the like: an entry of `names` is not reported, an entry of `body.tools` is. So `message.action` from a caller is missed, and any other variable or parameter with a name that the program chose is reported.",
    "Not reported when the same function writes `TABLE[key] = ...` before the read, as a cache or a registry does, although `TABLE[key] ??= ...` keeps an inherited function.",
    "A call about the key counts as a check when its result decides whether the value is used: `Object.hasOwn(TABLE, key)`, `NAMES.has(key)` and `isHandler(key)`, but also `/^[a-z]+$/u.test(key)`, `SEEN.has(key)` or a predicate that returns `key in TABLE`, which all let `constructor` through. A plain function counts only when the key is its first argument or the table is an argument too: `has(TABLE, key)`.",
    "Other checks are not seen, and the read is reported: `NAMES.some((name) => name === key)`, `key.startsWith(\"/\")`, a key taken from a list with `NAMES.find(...)`, from the match of a regular expression or from a conditional such as `Object.hasOwn(TABLE, name) ? name : \"start\"`, a function that throws for an unknown key, and a check in a calling function. A `key in TABLE` beside the read is not a check, because it also accepts `constructor`.",
    "The advice needs a table that exists: for `TABLE?.[key]`, check `TABLE` first, because `Object.hasOwn(undefined, key)` throws.",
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
