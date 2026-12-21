import { createRequire } from "node:module";

import { ruleTester, type RuleTester } from "./rules/_tester.js";

const require = createRequire(import.meta.url);
const { default: plugin } = require("../dist/query.js") as {
  default: { rules: Record<string, Parameters<RuleTester["run"]>[1]> };
};
const RULE_NAME = "infinite-query-property-order";
const rule = plugin.rules[RULE_NAME];
if (!rule) throw new Error(`Missing upstream rule ${RULE_NAME}`);

const tanstackImport = 'import { infiniteQueryOptions } from "@tanstack/react-query";';
const invalidOrder = [{ messageId: "invalidOrder" }];
const callbackOptions = "{ getNextPageParam: (page) => page.next, initialPageParam: 0, queryFn: fetchPage }";

ruleTester().run(RULE_NAME, rule, {
  valid: [
    {
      name: "accepts either relative order of the pagination callbacks after queryFn",
      code: `${tanstackImport}
infiniteQueryOptions({ queryFn: fetchPage, getNextPageParam: next, getPreviousPageParam: previous });`,
    },
    {
      name: "does not recognize an alias from an unrelated module",
      code: `import { infiniteQueryOptions as makePages } from "./pagination";
makePages(${callbackOptions});`,
    },
    {
      name: "does not recognize a parameter that shadows an aliased TanStack import",
      code: `import { infiniteQueryOptions as makePages } from "@tanstack/react-query";
export function options(makePages) {
  return makePages(${callbackOptions});
}`,
    },
    {
      name: "uses a computed key's value instead of its spelling",
      code: `${tanstackImport}
const getNextPageParam = "retry";
infiniteQueryOptions({ [getNextPageParam]: next, queryFn: fetchPage });`,
    },
    {
      name: "does not evaluate computed keys on unrelated calls",
      code: 'import assert from "node:assert/strict"; const configure = (options) => options; assert.throws(() => configure({ [1n / 0n]: true }), RangeError);',
    },
  ],
  invalid: [
    {
      name: "moves the deferred query function and keeps unrelated initializers in order",
      code: `${tanstackImport}
infiniteQueryOptions({
  getPreviousPageParam: makePrevious(),
  initialPageParam: initialCursor(),
  getNextPageParam: makeNext(),
  queryFn: async ({ pageParam }) => fetchPage(pageParam),
  queryKey: key(),
});`,
      output: `${tanstackImport}
infiniteQueryOptions({
  queryFn: async ({ pageParam }) => fetchPage(pageParam),
  getPreviousPageParam: makePrevious(),
  initialPageParam: initialCursor(),
  getNextPageParam: makeNext(),
  queryKey: key(),
});`,
      errors: invalidOrder,
    },
    {
      name: "covers aliases of TanStack APIs and quoted option keys",
      code: 'import { useSuspenseInfiniteQuery as usePages } from "@tanstack/react-query"; usePages({ "getNextPageParam": next, "queryFn"() { return fetchPage(); } });',
      output: 'import { useSuspenseInfiniteQuery as usePages } from "@tanstack/react-query"; usePages({ "queryFn"() { return fetchPage(); }, "getNextPageParam": next });',
      errors: invalidOrder,
    },
    {
      name: "resolves the TanStack value import through a same-name type parameter",
      code: `import { infiniteQueryOptions as makePages } from "@tanstack/react-query";
export function options<makePages>() {
  return makePages({ getNextPageParam: next, queryFn: () => fetchPage() });
}`,
      output: `import { infiniteQueryOptions as makePages } from "@tanstack/react-query";
export function options<makePages>() {
  return makePages({ queryFn: () => fetchPage(), getNextPageParam: next });
}`,
      errors: invalidOrder,
    },
    {
      name: "retains diagnostics for a CommonJS caller by its established name",
      code: `const { infiniteQueryOptions } = require("@tanstack/react-query");
infiniteQueryOptions(${callbackOptions});`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "retains diagnostics for an established name bound through a local alias",
      code: `import { infiniteQueryOptions as makePages } from "@tanstack/react-query";
const infiniteQueryOptions = makePages;
infiniteQueryOptions({ getNextPageParam: next, queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "detects a pagination callback between matched accessor definitions",
      code: `${tanstackImport}
infiniteQueryOptions({
  set queryFn(value) { remember(value); },
  getNextPageParam: next,
  get queryFn() { return fetchPage; },
});`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "keeps the diagnostic without reversing two factory calls",
      code: `${tanstackImport}
infiniteQueryOptions({ getNextPageParam: makeNext(), queryFn: makeQuery() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "keeps the diagnostic without changing a spread's override order",
      code: `${tanstackImport}
infiniteQueryOptions({ getNextPageParam: next, ...defaults, queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "keeps the diagnostic without moving the query function across a computed key",
      code: `${tanstackImport}
infiniteQueryOptions({ getNextPageParam: next, [key()]: fallback, queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "recognizes a computed key backed by a static pagination name",
      code: `${tanstackImport}
const cursorOption = "getNextPageParam";
infiniteQueryOptions({ [cursorOption]: next, queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "preserves when a pagination getter can replace the query function during a copy",
      code: `${tanstackImport}
const options = infiniteQueryOptions({
  get getNextPageParam() { this.queryFn = replacement; return next; },
  queryFn: () => fetchPage(),
});
export const copied = { ...options };`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "preserves a later getter that overrides the original pagination key",
      code: `${tanstackImport}
const options = infiniteQueryOptions({
  getNextPageParam: next,
  queryFn: () => fetchPage(),
  get getNextPageParam() { this.queryFn = replacement; return next; },
});
export const copied = { ...options };`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "reports a misordered TanStack call without evaluating its computed keys",
      code: `${tanstackImport}
infiniteQueryOptions({ getNextPageParam: next, [1n / 0n]: fallback, queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
    {
      name: "keeps the diagnostic and preserves comments",
      code: `${tanstackImport}
infiniteQueryOptions({ getNextPageParam: next, /* Fetches from the cursor. */ queryFn: () => fetchPage() });`,
      output: null,
      errors: invalidOrder,
    },
  ],
});
