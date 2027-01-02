import rule from "../../src/rules/no-raw-content-type-comparison.js";
import { ruleTester } from "./_tester.js";

const valid = (name: string, code: string, filename = "src/handler.ts") => ({ name, code, filename });
const invalid = (name: string, code: string, messageId: "caseSensitive" | "rawComparison") => ({
  name,
  code,
  filename: "src/handler.ts",
  errors: [{ messageId }],
});

const doublingConsts = (first: string, count = 60) => [
  `const v0 = ${first};`,
  ...Array.from({ length: count }, (_, index) => `const v${index + 1} = flag ? v${index} : v${index};`),
].join("\n");

const doublingHelpers = (first: string, depth: number) => [
  `const f0 = () => ${first};`,
  ...Array.from({ length: depth }, (_, index) => `const f${index + 1} = () => flag ? f${index}() : f${index}();`),
].join("\n");

const fanOutHelpers = (depth: number, fanOut: number) => [
  "const f0 = (x: string) => x;",
  ...Array.from({ length: depth }, (_, index) =>
    `const f${index + 1} = (x: string) => ${Array.from({ length: fanOut }, () => `f${index}(x)`).join(" || ")};`,
  ),
].join("\n");

ruleTester().run("no-raw-content-type-comparison", rule, {
  valid: [
    valid(
      "split then trim then toLowerCase equality",
      'const media = (req.headers.get("content-type") ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? ""; if (media === "application/json") {}',
    ),
    valid(
      "toLowerCase then split then trim equality",
      'const media = (req.headers.get("content-type") ?? "").toLowerCase().split(";")[0]?.trim(); if (media === "application/json") {}',
    ),
    valid(
      "split with at(0) and toLowerCase",
      'const media = (req.headers.get("content-type") ?? "").split(";").at(0)?.trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "split array destructuring with toLowerCase",
      'const [raw = ""] = (req.headers.get("content-type") ?? "").split(";"); if (raw.trim().toLowerCase() === "application/json") {}',
    ),
    valid(
      "replace semicolon parameters and toLowerCase",
      'const media = (req.headers.get("content-type") ?? "").replace(/;.*$/, "").trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "indexOf semicolon guarded slice and toLowerCase",
      'const ct = req.headers.get("content-type") ?? ""; const semi = ct.indexOf(";"); const media = (semi === -1 ? ct : ct.slice(0, semi)).trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "includes semicolon guarded slice and toLowerCase",
      'const ct = req.headers.get("content-type") ?? ""; const media = (ct.includes(";") ? ct.slice(0, ct.indexOf(";")) : ct).trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "regex capture of media type with toLowerCase",
      'const ct = req.headers.get("content-type") ?? ""; const media = ct.match(/^[^;]+/)?.[0]?.trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "lowercased startsWith without trailing semicolon",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.toLowerCase().startsWith("audio/wav")) {}',
    ),
    valid(
      "lowercased startsWith media prefix",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.toLowerCase().startsWith("audio/")) {}',
    ),
    valid(
      "lowercased includes",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.toLowerCase().includes("text/event-stream")) {}',
    ),
    valid(
      "toLocaleLowerCase includes",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.toLocaleLowerCase().includes("json")) {}',
    ),
    valid(
      "case-insensitive regex test",
      'const ct = req.headers.get("content-type") ?? ""; if (/^application\\/json(?:\\s*;|$)/i.test(ct)) {}',
    ),
    valid(
      "case-insensitive regex match",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.match(/^text\\/event-stream/i)) {}',
    ),
    valid(
      "case-insensitive RegExp constructor",
      'const ct = req.headers.get("content-type") ?? ""; if (new RegExp("^application/json", "i").test(ct)) {}',
    ),
    valid(
      "whitespace-only regex without i flag",
      'const ct = req.headers.get("content-type") ?? ""; if (/^\\s*$/.test(ct)) {}',
    ),
    valid(
      "null check",
      'const ct = req.headers.get("content-type"); if (ct === null) {}',
    ),
    valid(
      "undefined check",
      'const ct = req.headers.get("content-type"); if (ct !== undefined) {}',
    ),
    valid(
      "empty string check",
      'const ct = req.headers.get("content-type") ?? ""; if (ct === "") {}',
    ),
    valid(
      "truthiness check",
      'const ct = req.headers.get("content-type"); if (!ct || Boolean(ct)) {}',
    ),
    valid(
      "delimiter semicolon check",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.includes(";")) {}',
    ),
    valid(
      "indexOf semicolon check",
      'const ct = req.headers.get("content-type") ?? ""; const idx = ct.indexOf(";");',
    ),
    valid(
      "non-header Map get",
      'const map = new Map<string, string>(); if (map.get("content-type") === "application/json") {}',
    ),
    valid(
      "Map named headers",
      'const headers = new Map<string, string>(); if (headers.get("content-type") === "application/json") {}',
    ),
    valid(
      "URLSearchParams get",
      'const params = new URLSearchParams(); if (params.get("content-type") === "application/json") {}',
    ),
    valid(
      "different header name",
      'if (req.headers.get("x-content-type-options") === "nosniff") {}',
    ),
    valid(
      "passthrough in template string and function call",
      'const ct = req.headers.get("content-type") ?? "image/png"; const uri = `data:${ct};base64,abc`; send(ct, uri);',
    ),
    valid(
      "normalized switch statement",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase(); switch (media) { case "application/json": break; }',
    ),
    valid(
      "normalized Set.has lookup",
      'const ALLOWED = new Set(["application/json"]); const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? ""; if (ALLOWED.has(media)) {}',
    ),
    valid(
      "normalized Array.includes lookup",
      'const ALLOWED = ["application/json"]; const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? ""; if (ALLOWED.includes(media)) {}',
    ),
    valid(
      "reassigned let normalized later",
      'let ct = req.headers.get("content-type") ?? ""; ct = ct.split(";")[0].trim().toLowerCase(); if (ct === "application/json") {}',
    ),
    valid(
      "test file excluded",
      'if (req.headers.get("content-type") === "application/json") {}',
      "src/handler.test.ts",
    ),
    valid(
      "generated file excluded",
      'if (req.headers.get("content-type") === "application/json") {}',
      "src/generated/client.ts",
    ),
    valid(
      "doubling const chain with normalized header stays linear",
      `${doublingConsts('(req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? ""')}\nif (v60 === "application/json") {}`,
    ),
    valid(
      "doubling helper chain with normalized header stays linear",
      `${doublingHelpers('(req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? ""', 60)}\nif (f60() === "application/json") {}`,
    ),
    valid(
      "helper with early-return semicolon guard",
      'function parseMediaType(headers: Headers): string { const raw = headers.get("content-type"); if (!raw) return ""; const semi = raw.indexOf(";"); if (semi === -1) return raw.trim().toLowerCase(); return raw.slice(0, semi).trim().toLowerCase(); } if (parseMediaType(req.headers) === "application/json") {}',
    ),
    valid(
      "replace capture group stripping parameters",
      'const media = (req.headers.get("content-type") ?? "").toLowerCase().replace(/^([^;]+).*$/, "$1").trim(); if (media === "application/json") {}',
    ),
    valid(
      "ternary regex semicolon guard",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); const media = /;/.test(ct) ? ct.slice(0, ct.indexOf(";")).trim() : ct.trim(); if (media === "application/json") {}',
    ),
    valid(
      "symmetric A-Za-z character class regex",
      'const ct = req.headers.get("content-type") ?? ""; const m = ct.match(/^([A-Za-z0-9!#$%&\'*+.^_`|~-]+\\/[A-Za-z0-9!#$%&\'*+.^_`|~-]+)/); const media = m?.[1]?.toLowerCase() ?? null;',
    ),
    valid(
      "whitespace-stripped startsWith with trailing semicolon",
      'const normalized = (req.headers.get("content-type") ?? "").toLowerCase().replace(/\\s+/g, ""); if (normalized.startsWith("multipart/form-data;")) {}',
    ),
    valid(
      "ReadonlyMap headers param and object literal Map headers property",
      'function check(headers: ReadonlyMap<string, string>) { const table = { headers: new Map<string, string>() }; return table.headers.get("content-type") === "text" || headers.get("content-type") === "document"; }',
    ),
    valid(
      "raw header equality against opaque variable and string includes",
      'function headerChanged(res: Response, previous: string | null, logLine: string) { const ct = res.headers.get("content-type") ?? ""; return res.headers.get("content-type") !== previous || logLine.includes(ct); }',
    ),
    valid(
      "case-sensitive multipart boundary checks",
      'function hasBoundary(req: Request, expectedBoundary: string) { const ct = req.headers.get("content-type") ?? ""; const b = ct.match(/boundary=([^;\\s]+)/)?.[1]; return Boolean(b) && ct.includes(expectedBoundary); }',
    ),
    valid(
      "same-file helper called only with normalized media type",
      'function isJson(media: string) { return media === "application/json"; } const m = (req.headers.get("content-type") ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? ""; isJson(m);',
    ),
    valid(
      "helper param does not poison unrelated calls",
      'const nonEmpty = (s: string | null): string => s ?? ""; const rawHeader = nonEmpty(req.headers.get("content-type")); console.log(rawHeader); const format = nonEmpty(config.format); if (format === "application/json") {}',
    ),
    valid(
      "helper called with mixed raw and normalized args does not poison exact branch",
      'function matchType(value: string, exact: boolean): boolean { if (exact) return value === "application/json"; return value.toLowerCase().includes("json"); } const raw = req.headers.get("content-type") ?? ""; const media = raw.split(";", 1)[0]?.trim().toLowerCase() ?? ""; matchType(raw, false); matchType(media, true);',
    ),
    valid(
      "negated whitespace and semicolon regex class",
      'const media = (req.headers.get("content-type") ?? "").match(/^[^\\s;]+/)?.[0]?.toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "anchored wildcard case-insensitive regex",
      'const ct = req.headers.get("content-type") ?? ""; if (/^audio\\/.+$/i.test(ct) || /^application\\/json.*$/i.test(ct)) {}',
    ),
    valid(
      "inline case-insensitive modifier with nested group",
      'const ct = req.headers.get("content-type") ?? ""; if (/(?i:(?:application|text)\\/json(?:\\s*;|$))/.test(ct)) {}',
    ),
    valid(
      "helper fallthrough return after terminating semicolon guard",
      'function parseMediaType(headers: Headers): string { const raw = headers.get("content-type"); if (!raw) return ""; const semi = raw.indexOf(";"); if (semi !== -1) return raw.slice(0, semi).trim().toLowerCase(); return raw.trim().toLowerCase(); } if (parseMediaType(req.headers) === "application/json") {}',
    ),
    valid(
      "UPPER_SNAKE string constant includes check",
      'const EXPECTED_LOG = "content-type: application/json; charset=utf-8"; const ct = req.headers.get("content-type") ?? ""; if (EXPECTED_LOG.includes(ct)) {}',
    ),
    valid(
      "replace semicolon with whitespace and split OWS class",
      'const a = (req.headers.get("content-type") ?? "").replace(/;\\s*.*$/, "").trim().toLowerCase(); const b = (req.headers.get("content-type") ?? "").trim().toLowerCase().split(/[ \\t]*;/)[0]; if (a === "application/json" || b === "application/json") {}',
    ),
    valid(
      "Map.has and indirect Map headers property",
      'const seen = new Map<string, number>(); const ct = req.headers.get("content-type") ?? ""; const map = new Map<string, string>(); const table = { headers: map }; if (seen.has(ct) || table.headers.get("content-type") === "text") {}',
    ),
    valid(
      "combined leading whitespace and semicolon replace",
      'const media = (req.headers.get("content-type") ?? "").replace(/^\\s+|\\s*;.*$/g, "").toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "anchored case-insensitive regex after strip and trim without lowercasing",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim() ?? ""; if (/^application\\/(?:[\\w.+-]+\\+)?json$/i.test(media)) {}',
    ),
    valid(
      "charset capture group extraction from content-type",
      'const ct = res.headers.get("content-type") ?? ""; const charset = ct.match(/charset="?([a-z0-9_-]+)"?/i)?.[1]?.toLowerCase(); if (charset === "utf-8") {}',
    ),
    valid(
      "lowercase character class media type capture regex",
      'const ct = req.headers.get("content-type") ?? ""; const media = ct.match(/^\\s*([a-z0-9!#$%&\'*+.^_`|~-]+\\/[a-z0-9!#$%&\'*+.^_`|~-]+)/i)?.[1]?.toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "conditional semicolon index passed to slice and substring",
      'const ct = req.headers.get("content-type") ?? ""; const semi = ct.indexOf(";"); const a = ct.slice(0, semi === -1 ? undefined : semi).trim().toLowerCase(); const b = ct.substring(0, semi < 0 ? ct.length : semi).trim().toLowerCase(); if (a === "application/json" && b === "application/json") {}',
    ),
    valid(
      "primary media type extracted by slicing at slash",
      'const ct = req.headers.get("content-type") ?? ""; const slash = ct.indexOf("/"); const primary = slash === -1 ? "" : ct.slice(0, slash).trim().toLowerCase(); if (primary === "image") {}',
    ),
    valid(
      "dynamic RegExp flags parameter not assumed case-sensitive",
      'function match(req: Request, flags = "i") { const ct = req.headers.get("content-type") ?? ""; return new RegExp("^application/json(?:\\\\s*;|$)", flags).test(ct); }',
    ),
    valid(
      "indirect Map alias assigned to headers variable",
      'const backing = new Map<string, string>(); const headers = backing; if (headers.get("content-type") === "application/json") {}',
    ),
    valid(
      "named backreference in regex does not trigger case-sensitive letter check",
      'const ct = req.headers.get("content-type") ?? ""; const quoted = /(?<q>["\'])([^"\']+)\\k<q>/.exec(ct);',
    ),
    valid(
      "string-typed UPPER_SNAKE parameter includes check",
      'function check(EXPECTED_LOG: string, req: Request) { const ct = req.headers.get("content-type") ?? ""; return EXPECTED_LOG.includes(ct); }',
    ),
    valid(
      "helper comparing param called with both raw header and non-header string",
      'function isJson(value: string) { return value === "application/json"; } const raw = req.headers.get("content-type") ?? ""; isJson(raw); isJson(fallbackKind);',
    ),
    valid(
      "comparing two raw Content-Type headers against each other",
      'const a = req.headers.get("content-type"); const b = res.headers.get("content-type"); if (a === b) {}',
    ),
    valid(
      "unclosed character class with many backslashes stays linear",
      `const ct = req.headers.get("content-type") ?? ""; if (new RegExp("[" + "${"\\\\".repeat(60)}", "i").test(ct)) {}`,
    ),
    valid(
      "unclosed character classes in split regex stay linear",
      `const ct = req.headers.get("content-type") ?? ""; const parts = ct.split(new RegExp("${"[ ".repeat(200)};"));`,
    ),
    valid(
      "many unclosed groups in regex stay linear",
      `const ct = req.headers.get("content-type") ?? ""; if (new RegExp("${"(".repeat(1000)}", "i").test(ct)) {}`,
    ),
    valid(
      "assert.match with case-insensitive parameter-aware regex",
      'const ct = req.headers.get("content-type") ?? ""; assert.match(ct, /^application\\/json(?:\\s*;|$)/i); assert.doesNotMatch(ct, /text\\/html/i);',
    ),
    valid(
      "non-header Map named req does not trigger Express req.get check",
      'const req = new Map<string, string>(); if (req.get("content-type") === "application/json") {}',
    ),
    valid(
      "string properties on objects do not trigger collection membership",
      'const ct = req.headers.get("content-type") ?? ""; if (obj.logLine.includes(ct) || obj.charset.includes(ct) || CONFIG.EXPECTED_LOG.includes(ct)) {}',
    ),
    valid(
      "passthrough helper normalizing content-type",
      'const normalize = (s: string) => s.split(";")[0]?.trim().toLowerCase() ?? ""; const media = normalize(req.headers.get("content-type") ?? ""); if (media === "application/json") {}',
    ),
    valid(
      "object property overwritten with normalized media type",
      'const info = { type: req.headers.get("content-type") ?? "" }; info.type = info.type.split(";")[0]?.trim().toLowerCase() ?? ""; if (info.type === "application/json") {}',
    ),
    valid(
      "stripped trimmed lowercased endsWith suffix",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim().toLowerCase() ?? ""; if (media.endsWith("+json")) {}',
    ),
    valid(
      "leading spread argument stops parameter mapping",
      'function check(a: string, b: string) { return b === "application/json"; } const ct = req.headers.get("content-type") ?? ""; check(...args, ct);',
    ),
    valid(
      "nullable Map union receiver on has check",
      'function check(counts: Map<string, number> | undefined, req: Request) { const ct = req.headers.get("content-type") ?? ""; return counts?.has(ct); }',
    ),
    valid(
      "class private field Map and object literal Map on has check",
      'class Tracker { #counts = new Map<string, number>(); track(req: Request) { const ct = req.headers.get("content-type") ?? ""; const obj = { cache: new Map<string, number>() }; return this.#counts.has(ct) || obj.cache.has(ct); } }',
    ),
    valid(
      "RFC 9110 OWS character classes and CRLF strip regexes",
      'const a = (req.headers.get("content-type") ?? "").replace(/;[^\\r\\n]*$/, "").trim().toLowerCase(); const b = (req.headers.get("content-type") ?? "").match(/^[^ \\t;]+/)?.[0]?.toLowerCase(); const c = (req.headers.get("content-type") ?? "").replace(/;[\\t ]*.*$/, "").trim().toLowerCase(); if (a === "application/json" || b === "application/json" || c === "application/json") {}',
    ),
    valid(
      "trimStart followed by trimEnd normalizes whitespace",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trimStart().trimEnd().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "unreassigned let semicolon index in slice guard",
      'const ct = req.headers.get("content-type") ?? ""; let semi = ct.indexOf(";"); const media = (semi === -1 ? ct : ct.slice(0, semi)).trim().toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "localeCompare with accent or base sensitivity after strip and trim",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim() ?? ""; if (media.localeCompare("application/json", undefined, { sensitivity: "accent" }) === 0 || media.localeCompare("application/json", "en", { sensitivity: "base" }) === 0) {}',
    ),
    valid(
      "deep 135-level doubling const DAG hitting MAX_EXPR_DEPTH stays linear",
      `${doublingConsts('req.headers.get("content-type") ?? ""', 135)}\nif (v135 === "application/json") {}`,
    ),
    valid(
      "grouped optional whitespace before semicolon in regex",
      'const ct = req.headers.get("content-type") ?? ""; if (/^application\\/json(?:\\s*);/i.test(ct) || /^application\\/json(?:[ \\t]*);/i.test(ct) || /^(?:application\\/json\\s*);/i.test(ct)) {}',
    ),
    valid(
      "replace leading OWS and non-whitespace non-semicolon capture group",
      'const media = (req.headers.get("content-type") ?? "").replace(/^\\s*([^;\\s]+).*$/, "$1").toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "deeply nested Array.from on headers does not overflow stack",
      `const ct = ${"Array.from(".repeat(20)}headers${")".repeat(20)}.find(([k]) => k === "content-type")?.[1]; if (ct === "application/json") {}`,
    ),
    valid(
      "4-level 40-way fan-out passthrough helper stays linear",
      `${fanOutHelpers(4, 40)}\nconst ct = req.headers.get("content-type") ?? ""; if (f4(ct) === "application/json") {}`,
    ),
    valid(
      "object passed to helper mutator does not trigger false positive on property read",
      'const info = { type: req.headers.get("content-type") ?? "" }; normalizeInfo(info); if (info.type === "application/json") {}',
    ),
    valid(
      "object aliased and mutated via alias does not trigger false positive on original property read",
      'const info = { type: req.headers.get("content-type") ?? "" }; const alias = info; alias.type = alias.type.split(";")[0]?.trim().toLowerCase() ?? ""; if (info.type === "application/json") {}',
    ),
    valid(
      "helper with early falsy guard return does not poison normalized return",
      'function normalizeCt(raw: string | null) { if (!raw) return raw; return raw.split(";")[0]?.trim().toLowerCase() ?? null; } const ct = req.headers.get("content-type"); if (normalizeCt(ct) === "application/json") {}',
    ),
    valid(
      "endsWith after split and trimEnd without trimStart",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trimEnd().toLowerCase(); if (media?.endsWith("+json")) {}',
    ),
    valid(
      "replace with OWS before optional non-capturing semicolon group",
      'const media = (req.headers.get("content-type") ?? "").trim().replace(/\\s*(?:;.*)?$/, "").toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "split with OWS before non-capturing semicolon alternation",
      'const media = (req.headers.get("content-type") ?? "").trim().split(/[ \\t]*(?:;|$)/)[0]?.toLowerCase(); if (media === "application/json") {}',
    ),
    valid(
      "lazy quantified OWS before grouped semicolon in regex",
      'const ct = req.headers.get("content-type") ?? ""; if (/^(?:application\\/json\\s*?);/i.test(ct)) {}',
    ),
  ],
  invalid: [
    invalid(
      "case-sensitive includes on headers.get",
      'if (res.headers.get("content-type")?.includes("application/json")) {}',
      "caseSensitive",
    ),
    invalid(
      "case-sensitive startsWith on headers.get",
      'if (res.headers.get("Content-Type")?.startsWith("text/event-stream")) {}',
      "caseSensitive",
    ),
    invalid(
      "unstripped endsWith on headers.get",
      'if (res.headers.get("content-type")?.endsWith("+json")) {}',
      "rawComparison",
    ),
    invalid(
      "case-sensitive includes with const media type",
      'const JSON_TYPE = "application/json"; const ct = res.headers.get("content-type") ?? ""; if (ct.includes(JSON_TYPE)) {}',
      "caseSensitive",
    ),
    invalid(
      "case-sensitive includes with opaque identifier",
      'const ct = res.headers.get("content-type") ?? ""; if (ct.includes(expectedType)) {}',
      "caseSensitive",
    ),
    invalid(
      "case-sensitive regex test without i flag",
      'const ct = res.headers.get("content-type") ?? ""; if (/application\\/json/.test(ct)) {}',
      "caseSensitive",
    ),
    invalid(
      "case-sensitive regex match without i flag",
      'const ct = res.headers.get("content-type") ?? ""; if (ct.match(/^text\\/html/)) {}',
      "caseSensitive",
    ),
    invalid(
      "case-sensitive regex exec without i flag",
      'const ct = res.headers.get("content-type") ?? ""; const m = /application\\/json/.exec(ct);',
      "caseSensitive",
    ),
    invalid(
      "raw equality without stripping or lowercasing",
      'if (req.headers.get("content-type") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "lowercased equality without stripping parameters",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "stripped equality without lowercasing",
      'const ct = (req.headers.get("content-type") ?? "").split(";")[0]?.trim(); if (ct === "application/json") {}',
      "caseSensitive",
    ),
    invalid(
      "stripped array destructuring without lowercasing",
      'const [media] = (req.headers.get("content-type") ?? "").split(";"); if (media?.trim() === "application/json") {}',
      "caseSensitive",
    ),
    invalid(
      "raw inequality with literal on left",
      'const ct = req.headers.get("content-type"); if ("application/json" !== ct) {}',
      "rawComparison",
    ),
    invalid(
      "startsWith with trailing semicolon",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.startsWith("multipart/form-data;")) {}',
      "rawComparison",
    ),
    invalid(
      "lowercased startsWith with trailing semicolon",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.startsWith("multipart/form-data;")) {}',
      "rawComparison",
    ),
    invalid(
      "raw switch statement",
      'const ct = req.headers.get("content-type") ?? ""; switch (ct) { case "application/json": break; }',
      "rawComparison",
    ),
    invalid(
      "stripped switch without lowercasing",
      'const ct = (req.headers.get("content-type") ?? "").split(";")[0]?.trim(); switch (ct) { case "application/json": break; }',
      "caseSensitive",
    ),
    invalid(
      "raw Set.has membership check",
      'const ALLOWED = new Set(["application/json"]); const ct = req.headers.get("content-type") ?? ""; if (ALLOWED.has(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "raw Array.includes membership check",
      'const ALLOWED = ["application/json"]; const ct = req.headers.get("content-type") ?? ""; if (ALLOWED.includes(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "Hono c.req.header case-sensitive includes",
      'if (c.req.header("content-type")?.includes("application/json")) {}',
      "caseSensitive",
    ),
    invalid(
      "Hono req.header raw equality",
      'if (req.header("Content-Type") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Node req.headers bracket access",
      'if (req.headers["content-type"] === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Node req.headers bracket access with Array.isArray guard",
      'const raw = req.headers["content-type"]; const ct = Array.isArray(raw) ? raw[0] : raw; if (ct?.includes("json")) {}',
      "caseSensitive",
    ),
    invalid(
      "destructured headers parameter",
      'function handle({ headers }: Request) { if (headers.get("content-type")?.includes("json")) {} }',
      "caseSensitive",
    ),
    invalid(
      "destructured content-type property from headers",
      'const { "content-type": ct = "" } = req.headers; if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "header name via const alias",
      'const CT_HEADER = "Content-Type"; if (res.headers.get(CT_HEADER)?.includes("json")) {}',
      "caseSensitive",
    ),
    invalid(
      "chained const aliases with fallback",
      'const raw = res.headers.get("content-type"); const ct = raw ?? ""; const trimmed = ct.trim(); if (trimmed.startsWith("text/html")) {}',
      "caseSensitive",
    ),
    invalid(
      "same-file helper returning raw header",
      'const readCt = (res: Response) => res.headers.get("content-type") ?? ""; if (readCt(res) === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "doubling const chain with raw header stays linear",
      `${doublingConsts('req.headers.get("content-type") ?? ""')}\nif (v60 === "application/json") {}`,
      "rawComparison",
    ),
    invalid(
      "doubling helper chain with raw header within depth cap",
      `${doublingHelpers('req.headers.get("content-type") ?? ""', 3)}\nif (f3() === "application/json") {}`,
      "rawComparison",
    ),
    invalid(
      "split without trim fails on OWS before semicolon",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.toLowerCase(); if (media === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "split on semicolon-space does not strip tight parameters",
      'const media = (req.headers.get("content-type") ?? "").split("; ")[0]?.trim().toLowerCase(); if (media === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "replace only charset parameter leaves other parameters",
      'const media = (req.headers.get("content-type") ?? "").replace(/; charset=.*$/i, "").trim().toLowerCase(); if (media === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "case-sensitive indexOf on content-type",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.indexOf("application/json") !== -1) {}',
      "caseSensitive",
    ),
    invalid(
      "array indexOf membership on raw content-type",
      'const ALLOWED = ["application/json", "text/plain"]; const ct = req.headers.get("content-type") ?? ""; if (ALLOWED.indexOf(ct) !== -1) {}',
      "rawComparison",
    ),
    invalid(
      "same-file helper parameter receives raw content-type",
      'function isJson(contentType: string) { return contentType === "application/json"; } const ct = req.headers.get("content-type") ?? ""; isJson(ct);',
      "rawComparison",
    ),
    invalid(
      "switch with enum-like member case",
      'const MediaType = { JSON: "application/json" }; const ct = req.headers.get("content-type") ?? ""; switch (ct) { case MediaType.JSON: break; }',
      "rawComparison",
    ),
    invalid(
      "case-insensitive regex anchored with dollar rejects parameters",
      'const ct = req.headers.get("content-type") ?? ""; if (/^application\\/json$/i.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "case-insensitive regex with literal semicolon rejects OWS",
      'const ct = req.headers.get("content-type") ?? ""; if (/^multipart\\/form-data;/i.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "toUpperCase without stripping parameters",
      'const ct = (req.headers.get("content-type") ?? "").toUpperCase(); if (ct === "APPLICATION/JSON") {}',
      "rawComparison",
    ),
    invalid(
      "template literal wrapping raw header",
      'const ct = `${req.headers.get("content-type") ?? ""}`; if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "empty string concat preserving raw header",
      'const ct = (req.headers.get("content-type") ?? "") + ""; if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "slice to length does not strip parameters",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.slice(0, ct.length) === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "match wildcard does not strip parameters",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.match(/.*/)?.[0] === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "no-op replace empty string preserves raw header",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.replace("", "") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Object.is raw comparison",
      'const ct = req.headers.get("content-type") ?? ""; if (Object.is(ct, "application/json")) {}',
      "rawComparison",
    ),
    invalid(
      "dynamic RegExp from const template without i flag",
      'const MEDIA = "application/json"; const ct = req.headers.get("content-type") ?? ""; if (new RegExp(`^${MEDIA}`).test(ct)) {}',
      "caseSensitive",
    ),
    invalid(
      "localeCompare on raw content-type",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.localeCompare("application/json") === 0) {}',
      "rawComparison",
    ),
    invalid(
      "new RegExp anchored dollar with i flag",
      'const ct = req.headers.get("content-type") ?? ""; if (new RegExp("^application/json$", "i").test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "replace leading whitespace only does not strip OWS before semicolon",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.replace(/^\\s+/, "").startsWith("multipart/form-data;")) {}',
      "rawComparison",
    ),
    invalid(
      "non-global whitespace replace does not strip OWS before semicolon",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.replace(/\\s/, "").startsWith("multipart/form-data;")) {}',
      "rawComparison",
    ),
    invalid(
      "replace leading whitespace only does not trim trailing OWS after split",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.split(";")[0]?.replace(/^\\s+/, "") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "inline case-sensitive modifier inside /i regex",
      'const ct = req.headers.get("content-type") ?? ""; if (/(?-i:application\\/json)(?:\\s*;|$)/i.test(ct)) {}',
      "caseSensitive",
    ),
    invalid(
      "semicolon check OR branch does not poison unrelated flag cache",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); const unrelated = flag === 1; const ok = ct.includes(";") || unrelated; const m1 = ok ? ct.slice(0, ct.indexOf(";")).trim() : ct.trim(); const m2 = unrelated ? ct.slice(0, ct.indexOf(";")).trim() : ct.trim(); if (m1 === "application/json" || m2 === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "whitespace-stripped startsWith with semicolon still requires case folding",
      'const ct = (req.headers.get("content-type") ?? "").replace(/\\s+/g, ""); if (ct.startsWith("multipart/form-data;")) {}',
      "caseSensitive",
    ),
    invalid(
      "string argument to match is case-sensitive",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.match("application/json")) {}',
      "caseSensitive",
    ),
    invalid(
      "string argument to search is case-sensitive",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.search("application/json") !== -1) {}',
      "caseSensitive",
    ),
    invalid(
      "conditional slice end with non-static fallback does not strip parameters",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); const semi = ct.indexOf(";"); const m = ct.slice(0, flag ? semi : maxLen).trim(); if (m === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "assert.match case-sensitive regex without i flag",
      'const ct = req.headers.get("content-type") ?? ""; assert.match(ct, /text\\/html/u);',
      "caseSensitive",
    ),
    invalid(
      "assert.doesNotMatch anchored dollar regex rejects parameters",
      'const ct = req.headers.get("content-type") ?? ""; assert.doesNotMatch(ct, /^application\\/json$/i);',
      "rawComparison",
    ),
    invalid(
      "assert.match literal semicolon rejects OWS",
      'const ct = req.headers.get("content-type") ?? ""; assert.match(ct, /^multipart\\/form-data;/i);',
      "rawComparison",
    ),
    invalid(
      "imported match from node:assert without i flag",
      'import { match } from "node:assert"; const ct = req.headers.get("content-type") ?? ""; match(ct, /text\\/html/);',
      "caseSensitive",
    ),
    invalid(
      "imported doesNotMatch from node:assert/strict anchored dollar",
      'import { doesNotMatch } from "node:assert/strict"; const ct = req.headers.get("content-type") ?? ""; doesNotMatch(ct, /^application\\/json$/i);',
      "rawComparison",
    ),
    invalid(
      "Next.js await headers() raw comparison",
      'async function check() { const h = await headers(); if (h.get("content-type") === "application/json") {} }',
      "rawComparison",
    ),
    invalid(
      "direct await headers() case-sensitive includes",
      'async function check() { if ((await headers()).get("content-type")?.includes("json")) {} }',
      "caseSensitive",
    ),
    invalid(
      "typed Headers parameter raw comparison",
      'function check(h: Headers) { if (h.get("content-type") === "application/json") {} }',
      "rawComparison",
    ),
    invalid(
      "nullable typed Headers parameter case-sensitive includes",
      'function check(h: Headers | undefined) { if (h?.get("content-type")?.includes("json")) {} }',
      "caseSensitive",
    ),
    invalid(
      "destructured renamed headers parameter raw comparison",
      'function check({ headers: h }: Request) { if (h.get("content-type") === "application/json") {} }',
      "rawComparison",
    ),
    invalid(
      "tuple headers.find destructured entry raw comparison",
      'const ct = headers.find(([name]) => name.toLowerCase() === "content-type")?.[1]; if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "tuple headers.find indexed entry with at(1)",
      'const ct = headers.find((entry) => entry[0].toLowerCase() === "content-type")?.at(1); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Object.entries(req.headers).find raw comparison",
      'const ct = Object.entries(req.headers).find(([k]) => k.toLowerCase() === "content-type")?.[1]; if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Express req.get without header keyword in file",
      'if (req.get("content-type") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "Node res.getHeader raw comparison",
      'if (res.getHeader("content-type") === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "readonly string array parameter membership",
      'function check(allowed: readonly string[], req: Request) { const ct = req.headers.get("content-type") ?? ""; return allowed.includes(ct); }',
      "rawComparison",
    ),
    invalid(
      "MemberExpression collection receiver options.contentTypes",
      'const ct = req.headers.get("content-type") ?? ""; if (options.contentTypes.includes(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "MemberExpression collection receiver this.allowed",
      'class Checker { allowed = ["application/json"]; check(req: Request) { const ct = req.headers.get("content-type") ?? ""; return this.allowed.includes(ct); } }',
      "rawComparison",
    ),
    invalid(
      "MemberExpression collection receiver CONFIG.ALLOWED",
      'const ct = req.headers.get("content-type") ?? ""; if (CONFIG.ALLOWED.includes(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "Object.values collection membership",
      'const ct = req.headers.get("content-type") ?? ""; if (Object.values(CONTENT_TYPES).includes(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "same-file passthrough helper returning unstripped content-type",
      'const clean = (s: string) => s.toLowerCase(); const ct = clean(req.headers.get("content-type") ?? ""); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "object property read holding raw content-type",
      'const info = { type: req.headers.get("content-type") ?? "" }; if (info.type === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "destructured object property holding raw content-type",
      'const { type } = { type: req.headers.get("content-type") ?? "" }; if (type === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "lowercased endsWith still breaks on parameters",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.endsWith("+json")) {}',
      "rawComparison",
    ),
    invalid(
      "stripped trimmed endsWith still requires case folding",
      'const media = (req.headers.get("content-type") ?? "").split(";")[0]?.trim() ?? ""; if (media.endsWith("+json")) {}',
      "caseSensitive",
    ),
    invalid(
      "includes with literal semicolon after media type rejects OWS",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.includes("application/json;")) {}',
      "rawComparison",
    ),
    invalid(
      "indexOf with literal semicolon after media type rejects OWS",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.indexOf("text/html;") !== -1) {}',
      "rawComparison",
    ),
    invalid(
      "startsWith media type and semicolon parameter rejects OWS",
      'const ct = (req.headers.get("content-type") ?? "").toLowerCase(); if (ct.startsWith("text/html; charset=utf-8")) {}',
      "rawComparison",
    ),
    invalid(
      "helper with TypeScript this parameter tracks following content-type param",
      'function isJson(this: void, ct: string) { return ct === "application/json"; } const ct = req.headers.get("content-type") ?? ""; isJson(ct);',
      "rawComparison",
    ),
    invalid(
      "localeCompare with base sensitivity on unstripped content-type",
      'const ct = req.headers.get("content-type") ?? ""; if (ct.localeCompare("application/json", undefined, { sensitivity: "base" }) === 0) {}',
      "rawComparison",
    ),
    invalid(
      "trim before replace semicolon leaves OWS before semicolon",
      'const media = (req.headers.get("content-type") ?? "").trim().replace(/;.*$/, "").toLowerCase(); if (media === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "trim before slice semicolon leaves OWS before semicolon",
      'const ct = (req.headers.get("content-type") ?? "").trim(); const semi = ct.indexOf(";"); const media = (semi === -1 ? ct : ct.slice(0, semi)).toLowerCase(); if (media === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "depth-truncated outer helper does not poison inner helper cache",
      'const f0 = () => req.headers.get("content-type") ?? ""; const f1 = () => f0(); const f2 = () => f1(); const f3 = () => f2(); const f4 = () => f3(); if (f4() === "application/json") {} if (f1() === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "30-level doubling DAG behind depth-truncated helper stays linear and does not poison inner helper",
      `const f0 = () => req.headers.get("content-type") ?? ""; const f1 = () => f0(); const f2 = () => f1(); const f3 = () => f2(); const f4 = () => { ${doublingConsts("f3()", 30)} return v30; }; if (f4() === "application/json") {} if (f1() === "application/json") {}`,
      "rawComparison",
    ),
    invalid(
      "non-capturing group immediately before semicolon without OWS rejects OWS",
      'const ct = req.headers.get("content-type") ?? ""; if (/^(?:application\\/json);/i.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "toString preserves raw content-type state",
      'const ct = (req.headers.get("content-type") ?? "").toString(); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "single-arg slice(0) preserves raw content-type state",
      'const ct = (req.headers.get("content-type") ?? "").slice(0); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "single-arg substring(0) preserves raw content-type state",
      'const ct = (req.headers.get("content-type") ?? "").substring(0); if (ct === "application/json") {}',
      "rawComparison",
    ),
    invalid(
      "regex with closing group immediately before semicolon rejects OWS",
      'const ct = req.headers.get("content-type") ?? ""; if (/^(application\\/json);/i.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "regex with dollar anchor inside trailing group rejects parameters",
      'const ct = req.headers.get("content-type") ?? ""; if (/^(application\\/json$)/i.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "regex with inline i modifier wrapping anchored dollar rejects parameters",
      'const ct = req.headers.get("content-type") ?? ""; if (/(?i:^application\\/json$)/.test(ct)) {}',
      "rawComparison",
    ),
    invalid(
      "3-level 40-way fan-out passthrough helper stays linear and catches raw comparison",
      `${fanOutHelpers(3, 40)}\nconst ct = req.headers.get("content-type") ?? ""; if (f3(ct) === "application/json") {}`,
      "rawComparison",
    ),
  ],
});
