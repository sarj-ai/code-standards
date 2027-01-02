import rule from "../../src/rules/prefer-next-request-next-url.js";
import { ruleTester } from "./_tester.js";

const FILE = "app/api/orders/route.ts";
const silent = (name: string, code: string) => ({ name, code, filename: FILE });

ruleTester().run("prefer-next-request-next-url", rule, {
  valid: [
    silent(
      "uses request.nextUrl.searchParams directly",
      'import { type NextRequest, NextResponse } from "next/server";\nexport function GET(request: NextRequest) {\n  return NextResponse.json({ q: request.nextUrl.searchParams.get("q") });\n}',
    ),
    silent(
      "plain Web Request has no nextUrl",
      'import { NextResponse } from "next/server";\nexport function GET(request: Request) {\n  return NextResponse.json({ q: new URL(request.url).searchParams.get("q") });\n}',
    ),
    silent(
      "union with plain Request does not guarantee nextUrl",
      'import { type NextRequest } from "next/server";\nexport function read(request: NextRequest | Request) {\n  return new URL(request.url).searchParams.get("q");\n}',
    ),
    silent(
      "Pick<NextRequest, 'url'> does not guarantee nextUrl",
      'import { type NextRequest } from "next/server";\nexport function read(request: Pick<NextRequest, "url">) {\n  return new URL(request.url).searchParams.get("q");\n}',
    ),
    silent(
      "reading pathname keeps new URL because NextURL strips basePath",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  return `${url.origin}${url.pathname}`;\n}',
    ),
    silent(
      "mixed pathname and searchParams reads keep new URL",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  return { path: url.pathname, q: url.searchParams.get("q") };\n}',
    ),
    silent(
      "passing new URL(req.url) to a helper expecting URL stays silent",
      'import { type NextRequest } from "next/server";\ndeclare function list(url: URL): Response;\nexport function GET(req: NextRequest) {\n  return list(new URL(req.url));\n}',
    ),
    silent(
      "mutating searchParams on a fresh URL copy stays silent",
      'import { NextRequest } from "next/server";\nexport function POST(req: NextRequest) {\n  const url = new URL(req.url);\n  url.searchParams.set("room", "1");\n  return new NextRequest(url);\n}',
    ),
    silent(
      "mutating searchParams directly via set stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  new URL(req.url).searchParams.set("a", "1");\n}',
    ),
    silent(
      "mutating aliased searchParams variable stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const sp = new URL(req.url).searchParams;\n  sp.delete("token");\n  return sp.toString();\n}',
    ),
    silent(
      "mutating destructured searchParams stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const { searchParams } = new URL(req.url);\n  searchParams.append("a", "1");\n  return searchParams.get("a");\n}',
    ),
    silent(
      "passing searchParams to an unknown helper stays silent in case it mutates",
      'import { type NextRequest } from "next/server";\ndeclare function normalize(sp: URLSearchParams): string;\nexport function GET(req: NextRequest) {\n  return normalize(new URL(req.url).searchParams);\n}',
    ),
    silent(
      "returning searchParams directly stays silent in case callers mutate it",
      'import { type NextRequest } from "next/server";\nexport function paramsOf(req: NextRequest) {\n  return new URL(req.url).searchParams;\n}',
    ),
    silent(
      "new URL with second base argument stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return new URL(req.url, "https://example.com").searchParams.get("q");\n}',
    ),
    silent(
      "shadowed URL constructor stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  class URL { searchParams = new URLSearchParams(); constructor(public href: string) {} }\n  return new URL(req.url).searchParams.get("q");\n}',
    ),
    silent(
      "NextRequest imported from another module stays silent",
      'import type { NextRequest } from "./local-types";\nexport function GET(req: NextRequest) {\n  return new URL(req.url).searchParams.get("q");\n}',
    ),
    silent(
      "shadowed local NextRequest type stays silent",
      'import type { NextRequest as Imported } from "next/server";\ntype NextRequest = { url: string };\nexport type Keep = Imported;\nexport function GET(req: NextRequest) {\n  return new URL(req.url).searchParams.get("q");\n}',
    ),
    silent(
      "destructured with extra properties stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const { pathname, searchParams } = new URL(req.url);\n  return [pathname, searchParams.get("q")];\n}',
    ),
    silent(
      "reassigned url variable stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  let url = new URL(req.url);\n  url = new URL("https://example.com");\n  return url.searchParams.get("q");\n}',
    ),
    silent(
      "reassigned request variable stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  let current: NextRequest | Request = req;\n  current = new Request("https://example.com");\n  return new URL(current.url).searchParams.get("q");\n}',
    ),
    silent(
      "unused url variable stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  return Boolean(url);\n}',
    ),
    silent(
      "req.nextUrl.searchParams mutated before reading new URL(req.url) stays silent",
      'import { type NextRequest } from "next/server";\nexport function middleware(req: NextRequest) {\n  req.nextUrl.searchParams.delete("token");\n  return new URL(req.url).searchParams.get("token");\n}',
    ),
    silent(
      "req.nextUrl.search mutated after capturing new URL(req.url) stays silent",
      'import { type NextRequest } from "next/server";\nexport function middleware(req: NextRequest) {\n  const url = new URL(req.url);\n  req.nextUrl.search = "";\n  return url.searchParams.get("token");\n}',
    ),
    silent(
      "forEach exposes mutable searchParams as 3rd callback argument so it stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  new URL(req.url).searchParams.forEach((v, k, params) => { if (!v) params.delete(k); });\n}',
    ),
    silent(
      "shadowed Readonly<T> type stays silent",
      'import { type NextRequest } from "next/server";\ntype Readonly<T> = { url: string };\nexport function GET(req: Readonly<NextRequest>) {\n  return new URL(req.url).searchParams.get("q");\n}',
    ),
    silent(
      "redeclared var url with URL type annotation stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  var url: URL;\n  var url = new URL(req.url);\n  return url.searchParams.get("q");\n}',
    ),
    silent(
      "exported const url stays silent to avoid changing public type or leaking nextUrl",
      'import { NextRequest } from "next/server";\nconst req = new NextRequest("https://example.com/?q=1");\nexport const url = new URL(req.url);\nexport const q = url.searchParams.get("q");',
    ),
    silent(
      "exported destructured searchParams stays silent",
      'import { NextRequest } from "next/server";\nconst req = new NextRequest("https://example.com/?q=1");\nexport const { searchParams } = new URL(req.url);\nexport const q = searchParams.get("q");',
    ),
    silent(
      "exported aliased searchParams stays silent",
      'import { NextRequest } from "next/server";\nconst req = new NextRequest("https://example.com/?q=1");\nexport const sp = new URL(req.url).searchParams;\nexport const q = sp.get("q");',
    ),
    silent(
      "destructured nextUrl mutated in same scope stays silent",
      'import { type NextRequest } from "next/server";\nexport function middleware(req: NextRequest) {\n  const { nextUrl } = req;\n  nextUrl.searchParams.delete("token");\n  return new URL(req.url).searchParams.get("token");\n}',
    ),
    silent(
      "assignment-destructured nextUrl mutated in same scope stays silent",
      'import { type NextRequest } from "next/server";\nexport function middleware(req: NextRequest) {\n  let nextUrl: NextRequest["nextUrl"];\n  ({ nextUrl } = req);\n  nextUrl.searchParams.delete("token");\n  return new URL(req.url).searchParams.get("token");\n}',
    ),
    silent(
      "destructured binding from new NextRequest is not NextRequest",
      'import { NextRequest } from "next/server";\nexport function test() {\n  const { ...fallback } = new NextRequest("https://example.com");\n  return new URL(fallback.url).searchParams.get("q");\n}',
    ),
    silent(
      "destructuring assignment write onto searchParams.get stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  ([new URL(req.url).searchParams.get] = [() => "patched"]);\n}',
    ),
    silent(
      "for-of assignment write onto searchParams.get stays silent",
      'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const sp = new URL(req.url).searchParams;\n  for (sp.get of [() => null]) {}\n}',
    ),
    silent(
      "computed SequenceExpression property key on req stays silent",
      'import { type NextRequest } from "next/server";\ndeclare function log(): void;\nexport function GET(req: NextRequest) {\n  return new URL(req[(log(), "url")]).searchParams.get("q");\n}',
    ),
  ],
  invalid: [
    {
      name: "direct searchParams.get on NextRequest",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return new URL(req.url).searchParams.get("room");\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return req.nextUrl.searchParams.get("room");\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "local const url used only for searchParams reads",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  const a = url.searchParams.get("a");\n  const b = url.searchParams.has("b");\n  return { a, b };\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = req.nextUrl;\n  const a = url.searchParams.get("a");\n  const b = url.searchParams.has("b");\n  return { a, b };\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "Object.fromEntries(new URL(req.url).searchParams)",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return Object.fromEntries(new URL(req.url).searchParams);\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return Object.fromEntries(req.nextUrl.searchParams);\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "for-of iteration over url.searchParams",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  const out: Record<string, string> = {};\n  for (const [k, v] of url.searchParams) out[k] = v;\n  return out;\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = req.nextUrl;\n  const out: Record<string, string> = {};\n  for (const [k, v] of url.searchParams) out[k] = v;\n  return out;\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "destructured searchParams from new URL(req.url)",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const { searchParams } = new URL(req.url);\n  return searchParams.getAll("tag");\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const { searchParams } = req.nextUrl;\n  return searchParams.getAll("tag");\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "aliased destructured searchParams via url variable",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  const { searchParams: query } = url;\n  return query.get("id");\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = req.nextUrl;\n  const { searchParams: query } = url;\n  return query.get("id");\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "aliased NextRequest import and local type alias",
      filename: FILE,
      code: 'import type { NextRequest as ServerRequest } from "next/server";\ntype ApiRequest = Readonly<ServerRequest>;\nexport const GET = (request: ApiRequest) => new URL(request.url).searchParams.get("q");',
      output: 'import type { NextRequest as ServerRequest } from "next/server";\ntype ApiRequest = Readonly<ServerRequest>;\nexport const GET = (request: ApiRequest) => request.nextUrl.searchParams.get("q");',
      errors: [{ messageId: "preferNextUrl", data: { name: "request" } }],
    },
    {
      name: "namespace import NextServer.NextRequest",
      filename: FILE,
      code: 'import type * as NextServer from "next/server";\nexport function GET(request: NextServer.NextRequest) {\n  return [...new URL(request.url).searchParams];\n}',
      output: 'import type * as NextServer from "next/server";\nexport function GET(request: NextServer.NextRequest) {\n  return [...request.nextUrl.searchParams];\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "request" } }],
    },
    {
      name: "new NextRequest variable without explicit annotation",
      filename: FILE,
      code: 'import { NextRequest } from "next/server";\nexport function check(raw: string) {\n  const req = new NextRequest(raw);\n  return new URL(req.url).searchParams.has("ok");\n}',
      output: 'import { NextRequest } from "next/server";\nexport function check(raw: string) {\n  const req = new NextRequest(raw);\n  return req.nextUrl.searchParams.has("ok");\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "globalThis.URL callee",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return new globalThis.URL(req.url).searchParams.get("q");\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return req.nextUrl.searchParams.get("q");\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "new URLSearchParams copy of searchParams is read-only",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const copy = new URLSearchParams(new URL(req.url).searchParams);\n  copy.set("page", "2");\n  return copy.toString();\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const copy = new URLSearchParams(req.nextUrl.searchParams);\n  copy.set("page", "2");\n  return copy.toString();\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "Array.from over searchParams is read-only",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return Array.from(new URL(req.url).searchParams, ([k]) => k);\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return Array.from(req.nextUrl.searchParams, ([k]) => k);\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "explicit URL type annotation reports without autofix",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url: URL = new URL(req.url);\n  return url.searchParams.get("q");\n}',
      output: null,
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "inline comment inside new URL skips autofix",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  return new URL(/* keep */ req.url).searchParams.get("q");\n}',
      output: null,
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "indirect destructuring with type annotation reports without autofix",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const url = new URL(req.url);\n  const { searchParams }: URL & { basePath?: never } = url;\n  return searchParams.get("q");\n}',
      output: null,
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
    {
      name: "read-only req.nextUrl.pathname and req.nextUrl.clone() alongside new URL(req.url) still reports",
      filename: FILE,
      code: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const path = req.nextUrl.pathname;\n  const copy = req.nextUrl.clone();\n  copy.pathname = "/next";\n  return { path, q: new URL(req.url).searchParams.get("q") };\n}',
      output: 'import { type NextRequest } from "next/server";\nexport function GET(req: NextRequest) {\n  const path = req.nextUrl.pathname;\n  const copy = req.nextUrl.clone();\n  copy.pathname = "/next";\n  return { path, q: req.nextUrl.searchParams.get("q") };\n}',
      errors: [{ messageId: "preferNextUrl", data: { name: "req" } }],
    },
  ],
});
