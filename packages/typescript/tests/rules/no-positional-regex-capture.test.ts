import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-positional-regex-capture.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "noPositionalRegexCapture" } as const;

const SIMPLE_BAD = [
  "const RE = /^([^:]+):(\\d+)$/;",
  "function parse(input: string) {",
  "  const match = RE.exec(input);",
  "  if (!match) return null;",
  "  return { host: match[1], port: match[2] };",
  "}",
].join("\n");

ruleTester().run("no-positional-regex-capture", rule, {
  valid: [
    {
      name: "allows named capture groups destructured from match.groups",
      code: `const RE = /^(?<host>[^:]+):(?<port>\\d+)$/;
      function parse(input: string) {
        const match = RE.exec(input);
        const { host, port } = match?.groups ?? {};
        return host && port ? { host, port } : null;
      }`,
    },
    {
      name: "allows named array destructuring of a regex match",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function parse(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        const [, host, port] = match;
        return { host, port };
      }`,
    },
    {
      name: "allows destructuring in matchAll for-of iteration",
      code: `function pairs(text: string) {
        const out: [string, string][] = [];
        for (const [, key, value] of text.matchAll(/(\\w+)=(\\w+)/g)) out.push([key, value]);
        return out;
      }`,
    },
    {
      name: "allows destructuring in Array.from matchAll callback",
      code: `function pairs(text: string) {
        return Array.from(text.matchAll(/(\\w+)=(\\w+)/g), ([, key, value]) => [key, value]);
      }`,
    },
    {
      name: "allows reading a single positive capture index multiple times",
      code: `const RE = /^v(\\d+)$/;
      function major(input: string) {
        const match = RE.exec(input);
        return match && match[1] ? Number(match[1]) : null;
      }`,
    },
    {
      name: "ignores index 0 alongside a single capture index",
      code: `const RE = /^v(\\d+)$/;
      function parse(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        return { raw: match[0], major: match[1], rawAt: match.at(0), majorAt: match.at(1) };
      }`,
    },
    {
      name: "ignores non-regex arrays from string split",
      code: `function splitPair(input: string) {
        const parts = input.split(":");
        return { first: parts[1], second: parts[2] };
      }`,
    },
    {
      name: "ignores plain tuple and array parameters",
      code: `function readTuple(path: readonly string[]) {
        return [path[1], path[2], path.at(3)];
      }`,
    },
    {
      name: "ignores non-RegExp .exec() on database handles",
      code: `function query(db: { exec(sql: string): string[] }) {
        const rows = db.exec("SELECT a, b FROM items");
        return [rows[1], rows[2]];
      }`,
    },
    {
      name: "ignores non-RegExp .exec() on zero-arg pipelines",
      code: `async function pipeline(redis: { multi(): { exec(): Promise<unknown[]> } }) {
        const results = await redis.multi().exec();
        return [results[1], results[2]];
      }`,
    },
    {
      name: "ignores global regex literal passed to .match()",
      code: `function tokens(text: string) {
        const items = text.match(/\\w+/g);
        if (!items) return null;
        return [items[0], items[1], items[2]];
      }`,
    },
    {
      name: "ignores global new RegExp passed to .match()",
      code: `function tokens(text: string) {
        const re = new RegExp("\\\\w+", "gi");
        const items = text.match(re);
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores dynamic-flags RegExp passed to .match()",
      code: `function tokens(text: string, flags: string) {
        const re = new RegExp("(\\\\w+):(\\\\d+)", flags);
        const items = text.match(re);
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores opaque RegExp parameter passed to .match()",
      code: `function tokens(text: string, re: RegExp) {
        const items = text.match(re);
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores one-arg RegExp copy of a global regex passed to .match()",
      code: `function tokens(text: string) {
        const globalRe = /\\w+/g;
        const copy = new RegExp(globalRe);
        const items = text.match(copy);
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores string.replace callbacks",
      code: `function swap(text: string) {
        return text.replace(/(\\w+):(\\d+)/, (_full, a, b) => b + ":" + a);
      }`,
    },
    {
      name: "ignores indexed assignment writes",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function mutate(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        match[1] = "override";
        return match[2];
      }`,
    },
    {
      name: "ignores indexed delete operations",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function remove(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        delete match[1];
        return match[2];
      }`,
    },
    {
      name: "ignores negative, fractional, string, and dynamic indices",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function edgeIndices(input: string, idx: number) {
        const match = RE.exec(input);
        if (!match) return null;
        return [match[-1], match[1.5], match[idx], match["2"], match[1]];
      }`,
    },
    {
      name: "tracks shadowed match bindings independently",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function shadowed(a: string, b: string) {
        const match = RE.exec(a);
        const first = match?.[1];
        {
          const match = RE.exec(b);
          const second = match?.[2];
          return [first, second];
        }
      }`,
    },
    {
      name: "ignores shadowed local RegExp class",
      code: `class RegExp { exec(s: string) { return [s, s, s]; } }
      function custom(input: string) {
        const re = new RegExp();
        const result = re.exec(input);
        return [result[1], result[2]];
      }`,
    },
    {
      name: "ignores let binding reassigned to a non-regex array",
      code: `const RE = /^([^:]+):(\\d+)$/;
      function mixed(input: string) {
        let parts: string[] | null = RE.exec(input);
        if (!parts) parts = input.split(":");
        return [parts[1], parts[2]];
      }`,
    },
    {
      name: "ignores indexing the outer array produced by spreading matchAll",
      code: `function firstTwoMatches(text: string) {
        const matches = [...text.matchAll(/(\\w+)=(\\d+)/g)];
        return [matches[1], matches[2]];
      }`,
    },
    {
      name: "ignores reduce accumulator parameter in matchAll reduction",
      code: `function collect(text: string) {
        return [...text.matchAll(/(\\w+)=(\\d+)/g)].reduce((acc: string[], match) => {
          return [acc[1] ?? "", acc[2] ?? "", match[1] ?? ""];
        }, []);
      }`,
    },
    {
      name: "ignores local helper called with both a regex match and an array literal",
      code: `const RE = /^(\\w+) (\\d+)$/;
      function extract(parts: readonly (string | undefined)[], year: number) {
        return [parts[1], parts[2], year];
      }
      function run(input: string) {
        const found = RE.exec(input);
        if (found) return extract(found, 2026);
        return extract([input, "a", "b"], 2026);
      }`,
    },
    {
      name: "ignores exported helper accepting a plain array",
      code: `export function extract(parts: readonly string[]) {
        return [parts[1], parts[2]];
      }`,
    },
    {
      name: "ignores non-RegExp .matchAll(url) on custom route matchers",
      code: `function matchRoutes(routeMatcher: { matchAll(url: URL): Iterable<string[]> }, url: URL) {
        const out: [string, string][] = [];
        for (const hit of routeMatcher.matchAll(url)) {
          out.push([hit[1] ?? "", hit[2] ?? ""]);
        }
        return out;
      }`,
    },
    {
      name: "ignores .matchAll() with a non-RegExp argument on an untyped or string receiver",
      code: `function scanWithCustomMatcher(text: string, customMatcher: { [Symbol.matchAll](s: string): IterableIterator<string[]> }) {
        const out: [string, string][] = [];
        for (const hit of text.matchAll(customMatcher)) {
          out.push([hit[1] ?? "", hit[2] ?? ""]);
        }
        return out;
      }`,
    },
    {
      name: "ignores shadowed local RegExpExecArray type alias",
      code: `type RegExpExecArray = readonly string[];
      function readShadowed(parts: RegExpExecArray) {
        return [parts[1], parts[2]];
      }`,
    },
    {
      name: "ignores one-arg new RegExp(config.pattern) passed to .match() when pattern type is unknown",
      code: `function scan(text: string, config: { pattern: string | RegExp }) {
        const items = text.match(new RegExp(config.pattern));
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores one-arg new RegExp(pattern) passed to .match() when parameter is union with RegExp",
      code: `function scan(text: string, pattern: string | RegExp) {
        const items = text.match(new RegExp(pattern));
        if (!items) return null;
        return [items[1], items[2]];
      }`,
    },
    {
      name: "ignores mutated private field when not annotated as RegExp",
      code: `class Custom {
        #runner: { exec(s: string): string[] } = { exec: (s) => [s, s, s] };
        swap(next: { exec(s: string): string[] }) {
          this.#runner = next;
        }
        run(input: string) {
          const hit = this.#runner.exec(input);
          return [hit[1], hit[2]];
        }
      }`,
    },
    {
      name: "ignores RegExpMatchArray annotations since global .match() also returns RegExpMatchArray",
      code: `function readTokens(tokens: RegExpMatchArray | null) {
        return tokens ? [tokens[1], tokens[2]] : null;
      }
      function tokenize(text: string) {
        const tokens: RegExpMatchArray | null = text.match(/[a-z]+/gu);
        return tokens ? [tokens[1], tokens[2]] : null;
      }`,
    },
    {
      name: "ignores this.pattern inside non-arrow nested functions that rebind this",
      code: `class Parser {
        readonly matcher = /^(\\w+):(\\d+)$/;
        buildRunner() {
          return function (this: { matcher: { exec(s: string): string[] } }, input: string) {
            const rows = this.matcher.exec(input);
            return [rows[1], rows[2]];
          };
        }
      }`,
    },
    {
      name: "ignores object pattern table overridden by trailing spread or duplicate key",
      code: `function parse(overrides: { pair: { exec(s: string): string[] } }, input: string) {
        const table = { pair: /^(\\w+):(\\d+)$/, ...overrides };
        const a = table.pair.exec(input);
        const dup = { pair: /^(\\w+):(\\d+)$/, pair: overrides.pair };
        const b = dup.pair.exec(input);
        return [a[1], a[2], b[1], b[2]];
      }`,
    },
    {
      name: "ignores readonly class field reassigned in constructor to a non-RegExp exec object",
      code: `class Runner {
        readonly matcher: { exec(s: string): string[] } = /^(\\w+):(\\d+)$/;
        constructor(override: { exec(s: string): string[] }) {
          this.matcher = override;
        }
        run(input: string) {
          const rows = this.matcher.exec(input);
          return [rows[1], rows[2]];
        }
      }`,
    },
    {
      name: "ignores nested object table when a nested property is mutated",
      code: `const STATE: { nested: { matcher: { exec(s: string): string[] } } } = {
        nested: { matcher: /^(\\w+):(\\d+)$/ },
      };
      function swap(custom: { exec(s: string): string[] }, input: string) {
        STATE.nested.matcher = custom;
        const rows = STATE.nested.matcher.exec(input);
        return [rows[1], rows[2]];
      }`,
    },
    {
      name: "ignores non-string custom .match() receiver",
      code: `interface SearchIndex {
        match(pattern: RegExp): readonly string[];
      }
      function readHits(index: SearchIndex) {
        const hits = index.match(/^user-/i);
        return [hits[1], hits[2]];
      }`,
    },
    {
      name: "ignores non-string custom .matchAll() receiver",
      code: `interface CatalogStore {
        matchAll(pattern: RegExp): Iterable<readonly [string, string, string]>;
      }
      function formatRows(store: CatalogStore) {
        const out: string[] = [];
        for (const row of store.matchAll(/^sku-/gi)) out.push(\`\${row[1]}=\${row[2]}\`);
        return out;
      }`,
    },
    {
      name: "ignores inferred, aliased and factory-created search providers",
      code: `function search(names: string[], open: () => { match(re: RegExp): string[] }) {
        const index = { match: (re: RegExp) => names.filter(name => re.test(name)) };
        const alias = index;
        const local = alias.match(/^(red|green)-(car|bike)$/);
        const remote = open().match(/sale/);
        return [local[1], local[2], remote.at(1), remote.at(2)];
      }`,
    },
    {
      name: "ignores custom matchAll on generic and nested receivers",
      code: `interface Store { matchAll(re: RegExp): string[][] }
      function search<T extends Store>(store: T, data: { index: Store }) {
        const local = store.matchAll(/id/g).map(row => [row[1], row[2]]);
        const remote = data.index.matchAll(/id/g).map(row => [row[1], row[2]]);
        return { local, remote };
      }`,
    },
    {
      name: "ignores a nested pattern table that escapes through an alias",
      code: `function list(text: string) {
        const config = Object.freeze({ patterns: { pair: /(a)(b)/ } });
        const patterns = config.patterns;
        patterns.pair = /(a)(b)/g;
        const words = text.match(config.patterns.pair);
        return [words?.[1], words?.[2]];
      }`,
    },
    {
      name: "ignores match flags on an overridable class field",
      code: `class Parser {
        readonly pattern = /(a)(b)/;
        list(text: string) {
          const words = text.match(this.pattern);
          return [words?.[1], words?.[2]];
        }
      }
      class All extends Parser { override readonly pattern = /(a)(b)/g; }`,
    },
    {
      name: "ignores let binding reused across separate single-capture regex matches",
      code: `const VERSION_RE = /^v(\\d+)$/;
      const QUOTED_RE = /^(['"])([^'"]*)\\1$/;
      function parseHeader(versionLine: string, quotedLine: string) {
        let match = VERSION_RE.exec(versionLine);
        const version = match?.[1];
        match = QUOTED_RE.exec(quotedLine);
        const value = match?.[2];
        return { version, value };
      }`,
    },
    {
      name: "ignores readonly class field typed as a non-RegExp interface",
      code: `interface LineExecutor {
        exec(input: string): readonly string[] | null;
      }
      class BaseParser {
        readonly matcher: LineExecutor = /^(\\w+):(\\d+)$/;
        extract(input: string) {
          const result = this.matcher.exec(input);
          return result ? [result[1], result[2]] : null;
        }
      }`,
    },
    {
      name: "ignores class field mutated via Object.assign(this, ...)",
      code: `class ConfigurableRunner {
        readonly matcher = /^(\\w+):(\\d+)$/;
        constructor(custom: { exec(s: string): string[] }) {
          Object.assign(this, { matcher: custom });
        }
        run(input: string) {
          const rows = this.matcher.exec(input);
          return [rows[1], rows[2]];
        }
      }`,
    },
    {
      name: "ignores unfrozen const object table mutated via Object.assign or local alias",
      code: `interface Runner { exec(input: string): readonly string[] | null; }
      const RUNNERS = { pair: /^(\\w+):(\\d+)$/ as Runner };
      const TABLE = { pair: /^(\\w+):(\\d+)$/ as Runner };
      function run(custom: Runner, input: string) {
        Object.assign(RUNNERS, { pair: custom });
        const alias = TABLE;
        alias.pair = custom;
        const a = RUNNERS.pair.exec(input);
        const b = TABLE.pair.exec(input);
        return [a?.[1], a?.[2], b?.[1], b?.[2]];
      }`,
    },
    {
      name: "ignores symbol-keyed metadata attached to a matchAll array",
      code: `const META = Symbol("meta");
      type Annotated = RegExpExecArray[] & { [META]?: readonly [string, string, string] };
      function readMeta(text: string) {
        const matches: Annotated = [...text.matchAll(/(\\w+)=(\\d+)/g)];
        matches[META] = ["scan", "v2", "utf8"];
        const meta = matches[META];
        return meta ? [meta[1], meta[2]] : null;
      }`,
    },
    {
      name: "ignores async and generator helpers returning a regex match",
      code: `const RE = /^(\\w+):(\\d+)$/;
      async function fetchMatch(input: string) { return RE.exec(input); }
      function* iterMatch(input: string) { return RE.exec(input); }
      function read(input: string) {
        const a = fetchMatch(input) as unknown as readonly string[];
        const b = iterMatch(input) as unknown as readonly string[];
        return [a[1], a[2], b[1], b[2]];
      }`,
    },
    { name: "skips .test.ts files", filename: "src/endpoint.test.ts", code: SIMPLE_BAD },
    { name: "skips .spec.ts files", filename: "src/endpoint.spec.ts", code: SIMPLE_BAD },
    { name: "skips tests directory files", filename: "tests/endpoint.ts", code: SIMPLE_BAD },
    { name: "skips generated directory files", filename: "src/generated/endpoint.ts", code: SIMPLE_BAD },
    { name: "skips files with @generated header", code: `// @generated\n${SIMPLE_BAD}` },
  ],
  invalid: [
    {
      name: "reports once on regex literal .exec() with two captures",
      code: `function parse(input: string) {
        const match = /^([^:]+):(\\d+)$/.exec(input);
        if (!match) return null;
        return { host: match[1], port: match[2] };
      }`,
      errors: [{ ...ERROR, line: 4, column: 24 }],
    },
    {
      name: "reports once even with three captures and repeated reads",
      code: `const RE = /^(\\d+)-(\\d+)-(\\d+)$/;
      function parseDate(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        const y = match[1] ? match[1] : "";
        return [y, match[2], match[3]];
      }`,
      errors: [ERROR],
    },
    {
      name: "reports new RegExp(...) and RegExp(...) .exec()",
      code: `function parse(input: string, flags: string) {
        const re1 = new RegExp("^(\\\\w+):(\\\\d+)$", flags);
        const m1 = re1.exec(input);
        const m2 = RegExp("^(\\\\w+):(\\\\d+)$").exec(input);
        return [m1?.[1], m1?.[2], m2?.[1], m2?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports parameter typed RegExp and RegExp | null",
      code: `function run(input: string, re: RegExp, opt: RegExp | null) {
        const a = re.exec(input);
        const b = opt?.exec(input);
        return [a?.[1], a?.[2], b?.[1], b?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports same-file function returning RegExp (return type and inferred)",
      code: `function makeRe(): RegExp { return getExternal(); }
      function buildRe() { return /^(\\w+):(\\d+)$/; }
      function run(input: string) {
        const a = makeRe().exec(input);
        const b = buildRe().exec(input);
        return [a?.[1], a?.[2], b?.[1], b?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports const pattern table and readonly class field .exec()",
      code: `const PATTERNS = { pair: /^(\\w+):(\\d+)$/ };
      class Parser {
        private readonly re = /^(\\w+)=(\\d+)$/;
        parse(input: string) {
          const a = PATTERNS.pair.exec(input);
          const b = this.re.exec(input);
          return [a?.[1], a?.[2], b?.[1], b?.[2]];
        }
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports non-global str.match() with literal, new RegExp(pattern), and const flags",
      code: `const FLAGS = "i";
      const RE_LITERAL = /^(\\w+):(\\d+)$/i;
      function parse(input: string, pat: string) {
        const a = input.match(RE_LITERAL);
        const b = input.match(new RegExp(pat));
        const c = input.match(new RegExp("^(\\\\w+):(\\\\d+)$", FLAGS));
        return [a?.[1], a?.[2], b?.[1], b?.[2], c?.[1], c?.[2]];
      }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports for-of over matchAll and spread alias",
      code: `function parseAll(text: string) {
        const out: string[] = [];
        for (const match of text.matchAll(/(\\w+)=(\\d+)/g)) {
          out.push(match[1] + ":" + match[2]);
        }
        const all = [...text.matchAll(/(\\w+)=(\\d+)/g)];
        for (const item of all) {
          out.push(item[1] + "=" + item[2]);
        }
        return out;
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports Array.from(matchAll, callback) and spread array callbacks",
      code: `function parseCallbacks(text: string) {
        const a = Array.from(text.matchAll(/(\\w+)=(\\d+)/g), (m) => [m[1], m[2]]);
        const b = [...text.matchAll(/(\\w+)=(\\d+)/g)].map((m) => [m[1], m[2]]);
        const c = [...text.matchAll(/(\\w+)=(\\d+)/g)].reduce<Record<string, string>>((acc, m) => {
          acc[m[1] ?? ""] = m[2] ?? "";
          return acc;
        }, {});
        return { a, b, c };
      }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports local alias of a proven regex match",
      code: `const RE = /^(\\w+):(\\d+)$/;
      function parse(input: string) {
        const match = RE.exec(input);
        if (!match) return null;
        const fields = match;
        return [fields[1], fields[2]];
      }`,
      errors: [ERROR],
    },
    {
      name: "reports let fallback reassignments and while-exec loop",
      code: `const A = /^(\\w+):(\\d+)$/;
      const B = /^(\\w+)=(\\d+)$/;
      function parse(input: string) {
        let match = A.exec(input);
        if (!match) match = B.exec(input);
        return match ? [match[1], match[2]] : null;
      }
      function scan(input: string) {
        const re = /(\\w+):(\\d+)/g;
        let hit: RegExpExecArray | null = null;
        const out: [string, string][] = [];
        while ((hit = re.exec(input)) !== null) {
          out.push([hit[1] ?? "", hit[2] ?? ""]);
        }
        return out;
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports nullish coalescing and conditional fallback of proven regex matches",
      code: `const A = /^(\\w+):(\\d+)$/;
      const B = /^(\\w+)=(\\d+)$/;
      function parse(input: string, alt: boolean) {
        const first = A.exec(input) ?? B.exec(input);
        const second = alt ? A.exec(input) : B.exec(input);
        return [first?.[1], first?.[2], second?.[1], second?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports parameters explicitly typed RegExpExecArray",
      code: `function fromExec(match: RegExpExecArray | null) {
        return match ? [match[1], match[2]] : null;
      }
      function fromReadonlyExec(match: Readonly<RegExpExecArray>) {
        return [match[1], match[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports non-escaping same-file helper only called with proven regex matches",
      code: `const RE = /^(\\w+):(\\d+)$/;
      function extract(match: readonly (string | undefined)[]) {
        return [match[1], match[2]];
      }
      function parse(input: string) {
        const hit = RE.exec(input);
        return hit ? extract(hit) : null;
      }`,
      errors: [ERROR],
    },
    {
      name: "reports private #pattern and static readonly PATTERN class fields",
      code: `class EndpointParser {
        readonly #privateRe = /^(\\w+):(\\d+)$/;
        #immutablePrivateRe = /^(\\w+)=(\\d+)$/;
        static readonly STATIC_RE = /^(\\w+)\\/(\\d+)$/;
        parseInstance(input: string) {
          const a = this.#privateRe.exec(input);
          const b = this.#immutablePrivateRe.exec(input);
          const c = EndpointParser.STATIC_RE.exec(input);
          return [a?.[1], a?.[2], b?.[1], b?.[2], c?.[1], c?.[2]];
        }
        static parseStatic(input: string) {
          const d = this.STATIC_RE.exec(input);
          return [d?.[1], d?.[2]];
        }
      }`,
      errors: [ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "reports ES2025 iterator helpers toArray, take, and drop on matchAll",
      code: `function parseIterators(text: string) {
        const a = text.matchAll(/(\\w+)=(\\d+)/g).toArray().map((m) => [m[1], m[2]]);
        const b = text.matchAll(/(\\w+)=(\\d+)/g).take(5).map((m) => [m[1], m[2]]);
        const c = text.matchAll(/(\\w+)=(\\d+)/g).drop(1).map((m) => [m[1], m[2]]);
        return { a, b, c };
      }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports Object.freeze and nested pattern tables",
      code: `const FROZEN = Object.freeze({
        pair: /^(\\w+):(\\d+)$/,
        nested: Object.freeze({
          route: /^(\\w+)\\/(\\d+)$/,
        }),
      });
      function parseFrozen(input: string) {
        const a = FROZEN.pair.exec(input);
        const b = FROZEN.nested.route.exec(input);
        return [a?.[1], a?.[2], b?.[1], b?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports one-arg new RegExp with template literal or string concatenation in .match()",
      code: `function parseDynamic(input: string, prefix: string) {
        const a = input.match(new RegExp(\`^\${prefix}:(\\\\w+):(\\\\d+)$\`));
        const b = input.match(new RegExp("^" + prefix + ":(\\\\w+):(\\\\d+)$"));
        return [a?.[1], a?.[2], b?.[1], b?.[2]];
      }`,
      errors: [ERROR, ERROR],
    },
    {
      name: "reports TS erased wrappers, optional chaining, and .at(n) reads",
      code: `const RE = /^(\\w+):(\\d+)$/;
      function parse(input: string) {
        const a = RE.exec(input);
        const b = RE.exec(input);
        const c = RE.exec(input);
        return [
          a![1],
          (a as RegExpExecArray)[2],
          b?.at(1),
          b?.at(2),
          c?.[1],
          c?.at(2),
        ];
      }`,
      errors: [ERROR, ERROR, ERROR],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-positional-regex-capture"])).resolves.toBeGreaterThan(0);
});
