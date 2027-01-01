// vitest: shared-module-graph
import { PREFER_SOME_OR_FIND_OVER_FILTER_DOCUMENTATION as DOCS } from "../../src/docs/prefer-some-or-find-over-filter.js";
import rule from "../../src/rules/prefer-some-or-find-over-filter.js";
import { ruleTester, withDefaults } from "./_tester.js";

const [tested, some, first, find] = DOCS.examples;
const report = (messageId: "find" | "some", name = "hits") => [{ messageId, data: { name } }];
const list = (use: string, filter = "xs.filter(ok)"): string => `function f(xs) { const hits = ${filter}; ${use} }`;
const count = (use: string): string => list(use, "xs.filter(ok).length");
const direct = (code: string) => ({ code, errors: [{ messageId: "direct" as const }] });
const EMPTY = "return hits.length === 0;";

ruleTester({ lang: "tsx" }).run("prefer-some-or-find-over-filter", rule, withDefaults({ filename: "src/list.tsx" }, {
  valid: [
    some.files[0].source,
    find.files[0].source,
    { filename: "src/generated/list.tsx", code: tested.files[0].source },

    ...[
      "", "return hits;", "return hits.length;", "return hits.length === 1;", "return hits.length > 1;", "return hits.length >= 0;",
      "return hits.length < 0;", "return hits.length <= 1;", "return hits.length === other;", "return 1 - hits.length;", "return -hits.length;",
      "return go(hits.length);", "return hits.length && go();", "return hits.length || 5;", "return (hits.length || n) > 0;", "if (go()) hits.length;",
      "return go() ? hits.length : 0;", "return hits ? 1 : 2;", "return hits.map(go);", "for (const hit of hits) go(hit);", "go(hits); return hits.length > 0;",
      "return hits.length > 0 ? hits.length : null;", "return hits.length > 0 ? hits : null;", "type Hits = typeof hits; return hits.length > 0;",
      "return hits[1];", "return hits[0] ?? hits[1];", "return hits[n];", "return hits.at(1);", "return hits.at(-1);", "return hits.at();", "return hits.at;",
      "return hits.at(0, go());", "return go(hits.at, 0);", "return go(0, hits.at);", "return hits.slice(0);", "return hits.at(0) === hits.at(-1);",
      "return xs[hits];", "hits[0] = go();", "delete hits[0];", "hits.length = 0;",
      "const [a, b] = hits; go(a, b);", "const [...all] = hits; go(all);", "const [,] = hits;", "const { length } = hits; go(length);", "[a] = hits;",
    ].map((use) => list(use)),
    ...["return hits;", "return hits + 1;", "return hits === 1;", "return hits > 1;", "return hits[0];", "return hits.length === n;", "go(hits); return hits > 0;", "return Boolean(n, hits);"].map(count),

    "export const hits = xs.filter(ok); export const none = hits.length === 0;",
    "const hits = xs.filter(ok); const none = hits.length === 0; export { hits, none };",
    "let hits = xs.filter(ok); if (hits.length === 0) hits = xs; go(hits.length > 0);",
    "let hits; hits = xs.filter(ok); go(hits.length > 0);",
    "const { hits } = xs.filter(ok); go(hits.length > 0);",
    "function f(xs, Boolean) { const hits = xs.filter(ok); return Boolean(hits.length); }",
    "function f(xs, Boolean) { const hits = xs.filter(Boolean); return hits.length > 0 ? hits[0] : n; }",
    ...[
      "xs.map(ok)", "filter(ok)", "xs", "xs.filter(ok).size", "xs.filter()", "xs.filter(ok, self)", "_.filter(xs, ok)", "xs.filter('.open')", "xs.filter({ open: true })",
      "xs.filter(...checks)", "xs.filter(eq(1))", "$(xs).filter(ok)", "$(xs).find(a).filter(ok)", "$rows.filter(ok)", "jQuery(xs).filter(ok)",
      "($('.panel')?.find('.row'))?.filter(ok)", "($('.panel')?.find('.row') ?? fallback).filter(ok)",
      "xs.filter((x) => { seen++; return x; })", "xs.filter((x) => { go(x); return x; })", "xs.filter((x) => (last = x))", "xs.filter((x) => x > n++)",
      "xs.filter((x) => !seen.has(x) && seen.add(x))", "xs.filter((x) => seen?.add(x))", "xs.filter((x) => { if (x) { seen.push(x); } return x; })",
      "xs.filter(async (x) => a(x))", "xs.filter(async (x) => { const y = await a(x); return y; })", "xs.filter((x) => delete x.a)", "xs.filter((x) => (go(x), x.a))",
      "xs.filter((x) => { if (!x) throw new Error(); return x; })", "xs.filter((x, _i, _a, _t = ++seen) => x > 0)",
      "xs.filter(function* (x) { const y = yield x; return y; })", "xs.filter((x) => Object.assign(x, a).b)", "xs.filter((x) => x.clear() === n)", "xs?.filter(ok)", "xs?.map(a).filter(ok)", "(xs?.filter(ok) as string[])",
    ].map((filter) => list(EMPTY, filter)),
    list("return !hits?.length;", "($('.panel')?.find('.row'))?.filter(ok)"),
    ...["push", "pop", "delete", "set", "splice", "reverse", "sort", "shift", "unshift", "fill", "copyWithin", "defineProperty", "defineProperties", "deleteProperty", "setPrototypeOf", "next"]
      .map((method) => list(EMPTY, `xs.filter((x) => seen.${method}(x))`)),
    ...["/a/g", "/a/y", "/a/giu", "/a/g satisfies RegExp", "new RegExp(p, 'g')", "new RegExp(p, 'y')", "RegExp(p, 'g')"]
      .map((pattern) => `const A = ${pattern}; ${list(EMPTY, "xs.filter((x) => A.test(x))")}`),
    `const BASE = /a/g; const A = BASE; ${list(EMPTY, "xs.filter((x) => A.test(x))")}`,
    `const FLAGS = "gu"; const A = new RegExp(p, FLAGS); ${list(EMPTY, "xs.filter((x) => A.test(x))")}`,
    ...["const [first] = hits!; return first;", "const [first] = hits; return first;", "return hits![0];", "return hits[0];", "return hits!.at(0);", "return hits.at(0);", "return !hits!.length;"]
      .map((use) => list(use, "xs?.filter(ok)")),
    list("return hits > 0;", "xs?.filter(ok).length"),
    list("return !hits;", "(xs?.filter(ok))!.length"),
    list("return hits > 0;", "xs.filter(ok).size"),
    ...[
      "ok", "(x) => x === n", "(x) => !x", "(x) => x?.a === n", "() => n.a", "(x, n) => n.a", "(x) => n[x]", "(...x) => x.a",
      "(x) => n || x.a === 1", "(x) => x === undefined || x.a === 1", "(x) => n || (x !== undefined && x.a === 1)",
      "(x) => (x === undefined ? true : x.a === 1)", "(x) => { if (x === undefined) return true; return x.a === 1; }",
      "(x) => (() => x.a) !== null", "(x) => a?.b(x.a)",
    ].map((callback) => list("return hits.length > 0 ? hits[0] : n;", `xs.filter(${callback})`)),

    ...["> 0", "!== 0", "=== 1", "> 1", "=== n"].map((test) => `go(xs.filter(ok).length ${test});`),
    "go(xs.filter(ok).length);", "go(xs.filter(ok).length || n);", "go(xs.filter(ok, self).length === 0);", "go(xs.map(ok).length === 0);", "go(xs.filter(ok).size === 0);",
    "go(xs?.filter(ok).length === 0);", "go((xs?.filter(ok))!.length === 0);", "go(!(xs?.filter(ok))!.length);",
    "go(xs.filter((x) => seen.add(x)).length === 0);", "go(xs.filter(ok).map(a).length === 0);",
    `const keep = (x) => { go(x); return x; }; ${list(EMPTY, "xs.filter(keep)")}`,
    `function keep(x) { go(x); return x; } ${list(EMPTY, "xs.filter(keep)")}`,
    `${list(EMPTY, "xs.filter(keep)")} const keep = (x) => { go(x); return x; };`,
    `${list(EMPTY, "xs.filter(keep)")} const keep = async (x) => a(x);`,
    `const raw = async (x) => a(x); const keep = raw; ${list(EMPTY, "xs.filter(keep)")}`,
    `function f(xs) { let keep = (x) => { go(x); return x; }; const hits = xs.filter(keep); return hits.length === 0; }`,
    `const selector = ".is-active"; ${list(EMPTY, "xs.filter(selector)")}`,
    `const criteria = { active: true }; ${list(EMPTY, "xs.filter(criteria)")}`,
    `const tag = \`active\`; ${list(EMPTY, "xs.filter(tag)")}`,
    `function f() { const rows = $("tr"); const hits = rows.filter((_i, el) => $(el).hasClass("active")); return hits.length === 0; }`,
    `const base = new RegExp("foo", "g"); const re = new RegExp(base); ${list(EMPTY, "xs.filter((x) => re.test(x))")}`,
    `function f(xs) { let last = ""; const hits = xs.filter((x) => { for (last of x.tags) {} return x.ok; }); return hits.length === 0; }`,
  ],
  invalid: [
    { code: tested.files[0].source, errors: report("some", "late") },
    { code: first.files[0].source, errors: report("find", "late") },

    ...[
      EMPTY, "return hits.length == 0;", "return hits.length !== 0;", "return hits.length != 0;", "return hits.length > 0;", "return hits.length <= 0;",
      "return hits.length >= 1;", "return hits.length < 1;", "return !hits.length;", "return !!hits.length;", "return Boolean(hits.length);",
      "return hits.length ? 1 : 2;", "if (hits.length) go();", "if (n && hits.length) go();", "if (hits.length || n) go();", "return !(n || hits.length);",
      "return hits?.length === 0;", "return hits!.length === 0;", "return (hits.length as number) > 0;", "if (hits.length > 0) go(); return hits.length === 0;",
      "return <p>{hits.length > 0 ? n : null}</p>;", "return () => hits.length > 0;", "xs.push(1); return hits.length > 0;",
    ].map((use) => ({ code: list(use), errors: report("some") })),
    ...["return hits === 0;", "return hits > 0;", "return !hits;", "return hits ? 1 : 2;", "if (hits) go(); return hits > 0;"].map((use) => ({ code: count(use), errors: report("some") })),
    ...[
      "return hits[0];", "return hits[0].id;", "return hits[0]!.id;", "return hits?.[0];", "return hits.at(0);", "return hits?.at(0)?.id;", "const [hit] = hits; go(hit);",
      "const [hit = n] = hits; go(hit);", "expect(hits[0]).toBe(n);",
    ].map((use) => ({ code: list(use), errors: report("find") })),
    ...[
      "xs.filter(Boolean)", "(xs ?? []).filter(ok)", "xs.filter(ok) as string[]", "xs.filter(a).filter(ok)", "xs.map(a).filter(ok)", "Object.values(xs).filter(ok)",
      "xs.filter((x): x is string => x !== null)", "xs.filter(function (x) { return x; })", "xs.filter((x) => { const y = a(x); if (y) return true; return y > 1; })",
      "xs.filter(((x: number) => x > 0) satisfies Check)",
      "xs['filter'](ok)", "xs.filter((x) => a(x))", "xs.filter((x) => /a/g.test(x))", "xs.filter((x) => -x > 1)", "xs.filter((x) => [...x].toSorted()[0])",
    ].map((filter) => ({ code: list(EMPTY, filter), errors: report("some") })),
    ...["(x) => x.a", "({ a }) => a", "Boolean", "(x) => x !== undefined && x.a === 1", "(x) => { const a = x.a; return a === 1; }", "function (x) { return x.a; }"].map((callback) => ({
      code: list("return hits.length > 0 ? hits[0] : n;", `xs.filter(${callback})`), errors: report("find"),
    })),
    ...["return !hits?.length;", "if (hits?.length) go();"].map((use) => ({ code: list(use, "xs?.filter(ok)"), errors: report("some") })),
    ...["return hits?.[0];", "return hits?.at(0);"].map((use) => ({ code: list(use, "xs?.filter(ok)"), errors: report("find") })),
    { code: list("return !hits;", "xs?.filter(ok).length"), errors: report("some") },
    { code: `const A = /a/iu; ${list(EMPTY, "xs.filter((x) => A.test(x))")}`, errors: report("some") },
    { code: `const A = new RegExp(p, "i"); ${list(EMPTY, "xs.filter((x) => A.test(x))")}`, errors: report("some") },
    ...["=== 0", "== 0", "<= 0", "< 1", ">= 1", "!= 0", "? 1 : 2"].map((test) => direct(`go(xs.filter(ok).length ${test});`)),
    ...[
      "go(!xs.filter(ok).length);", "go(!xs?.filter(ok).length);", "if (n && xs.filter(ok).length) go();",
      "const none = xs.filter(ok).length === 0;", "go(Boolean(xs.filter(ok).length));",
      "go((xs.filter(ok) satisfies readonly number[]).length > 0);", "go(xs.filter(ok).length > 1 - 1);",
    ].map(direct),
    { code: "let hits = xs.filter(ok); go(hits.length > 0);", errors: report("some") },
    { code: "const a = xs.filter(ok), b = xs.filter(no); go(a.length > 0, b[0]);", errors: [...report("some", "a"), ...report("find", "b")] },
  ],
}));
