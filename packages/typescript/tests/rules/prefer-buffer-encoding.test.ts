import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import { PREFER_BUFFER_ENCODING_DOCUMENTATION as DOCS } from "../../src/docs/prefer-buffer-encoding.js";
import rule from "../../src/rules/prefer-buffer-encoding.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "buffer-encoding-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, files: Readonly<Record<string, string>>): string {
  const directory = join(TEMP, name);
  mkdirSync(directory, { recursive: true });
  for (const [file, text] of Object.entries({ "package.json": "{}", ...files })) writeFileSync(join(directory, file), text);
  return join(directory, "src", "encode.ts");
}

const FLAG = '"compatibility_date": "2024-09-23", "compatibility_flags": ["nodejs_compat"]';
const NEXT = '{ "dependencies": { "next": "16.0.0" } }';
const PLAIN = project("plain", {});
const WORKER = project("worker", { "wrangler.jsonc": `{ ${FLAG} }` });
const TOML_WORKER = project("toml-worker", { "wrangler.toml": 'compatibility_date = "2025-01-01"\ncompatibility_flags = ["nodejs_compat"]' });
const NEXT_APP = project("next-app", { "package.json": NEXT });
const NEXT_WORKER = project("next-worker", { "package.json": NEXT, "wrangler.jsonc": `{ ${FLAG} }` });
const ASSET_WORKER = project("asset-worker", { "wrangler.jsonc": `{\n${FLAG},\n"assets": {} }` });
const OLD_WORKER = project("old-worker", { "wrangler.jsonc": '{ "name": "old" }' });
const COMMENTED_WORKER = project("commented-worker", { "wrangler.jsonc": `{ "compatibility_date": "2025-01-01", /* ${FLAG} */ }` });
const STAGING_WORKER = project("staging-worker", { "wrangler.jsonc": `{ "compatibility_date": "2025-01-01", "env": { "staging": { ${FLAG} } } }` });
const EARLY_WORKER = project("early-worker", { "wrangler.jsonc": '{ "compatibility_date": "2024-09-22", "compatibility_flags": ["nodejs_compat"] }' });
const NAMED_WORKER = project("named-worker", { "wrangler.json": `{ ${FLAG}, "env": { "production": { "name": "api" }, "staging": { ${FLAG} } } }` });
const UNFLAGGED_PRODUCTION = project("unflagged-production", { "wrangler.jsonc": `{ ${FLAG}, "env": { "production": { "compatibility_flags": [] } } }` });
const EARLY_PRODUCTION = project("early-production", { "wrangler.jsonc": `{ ${FLAG}, "env": { "production": { "compatibility_date": "2024-09-22" } } }` });
const WITHOUT_V2 = project("without-v2", { "wrangler.jsonc": `{ ${FLAG.replace("]", ', "no_nodejs_compat_v2"]')} }` });
const REFUSING_WORKER = project("refusing-worker", { "wrangler.jsonc": '{ "compatibility_date": "2025-01-01", "compatibility_flags": ["no_nodejs_compat"] }' });

project("outer", { "wrangler.jsonc": `{ ${FLAG} }` });
const NESTED = project("outer/packages/shared", {});

const HEX = 'export const hex = (bytes: Uint8Array) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");';
const SAFE = '.replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "")';
const SERVER = 'import "server-only"; ';
const hex = (bytes: string, write = 'b.toString(16).padStart(2, "0")'): string => `${SERVER}[...${bytes}].map((b) => ${write}).join("");`;
const chain = (steps: string, input = "String.fromCharCode(...bytes)"): string => `${SERVER}const bytes = new Uint8Array(32); export const url = btoa(${input})${steps};`;
const encode = (bytes: string, input: string): string => `${SERVER}export const encode = (${bytes}) => btoa(${input});`;
const REPAIR = `function repair(base64: string) { return base64${SAFE}; }`;
const loop = (body: string, joined = "text"): string => `${SERVER}export function encode(bytes: Uint8Array) { ${body} return btoa(${joined}); }`;

const silent = (name: string, code: string, filename = PLAIN) => ({ name, code, filename });
const reports = (name: string, code: string, encoding: string, bytes = "bytes") => ({ name, code, filename: PLAIN, errors: [{ messageId: "bytes", data: { encoding, bytes } }] });
const reportsHex = (name: string, code: string, filename = PLAIN) => ({ ...reports(name, code, "hex"), filename });
const reportsUrl = (name: string, code: string) => reports(name, code, "base64url");
const reportsText = (name: string, code: string) => ({ name, code, filename: PLAIN, errors: [{ messageId: "text" }] });

const PRIVATE_KEY = 'crypto.subtle.importKey("pkcs8", der, algorithm, false, ["sign"]);';

ruleTester().run("prefer-buffer-encoding", rule, {
  valid: [
    ...DOCS.examples.filter(({ outcome }) => outcome === "no-match").map(({ files, id }) => silent(id, files[0].source)),

    silent("a helper without proof of its runtime", HEX),
    silent("a helper of a Next.js package", HEX, NEXT_WORKER),
    silent("a Worker without nodejs_compat", HEX, OLD_WORKER),
    silent("a server file in a Worker without nodejs_compat", SERVER + HEX, OLD_WORKER),
    silent("nodejs_compat in a comment", HEX, COMMENTED_WORKER),
    silent("no_nodejs_compat", HEX, REFUSING_WORKER),
    silent("a Worker that also serves assets", HEX, ASSET_WORKER),
    silent("a component in a Worker package", HEX, `${WORKER}x`),
    silent("nodejs_compat for one environment", HEX, STAGING_WORKER),
    silent("an environment that removes nodejs_compat", HEX, UNFLAGGED_PRODUCTION),
    silent("an environment with an earlier date", HEX, EARLY_PRODUCTION),
    silent("no_nodejs_compat_v2", HEX, WITHOUT_V2),
    silent("a TOML configuration, which is not read", SERVER + HEX, TOML_WORKER),
    silent("a cloudflare: import without a configuration", `import { DurableObject } from "cloudflare:workers"; ${HEX}`),
    silent("a route module of another framework", HEX, PLAIN.replace("src/encode", "app/routes/room/route")),
    silent("a pages folder of another framework", HEX, PLAIN.replace("src", "src/pages/api")),
    silent("nodejs_compat before it had a global Buffer", HEX, EARLY_WORKER),
    silent("an imported Worker type, because a client can import the file", `import type { D1Database } from "./db"; ${HEX}`, NEXT_WORKER),
    silent("next/server, because a client can import the file", `import { NextResponse } from "next/server"; ${HEX}`),
    silent("components about servers", HEX, PLAIN.replace("src", "src/components/server")),
    silent("a client file in a server folder", `"use client"; ${HEX}`, PLAIN.replace("src", "src/server")),
    silent("a file that uses window", `${SERVER}${HEX} export const room = window.name;`),
    silent("a type import of next/headers", `import type { cookies } from "next/headers"; ${HEX}`),
    silent("a private key without a service account", `${HEX} ${PRIVATE_KEY}`),
    silent("a service account only in a comment", `${HEX} ${PRIVATE_KEY} // private_key`),
    silent("a commented import of a private key", `${HEX} const key = account.private_key; // ${PRIVATE_KEY}`),
    silent("a folder whose name only contains server", HEX, PLAIN.replace("src", "src/server-status")),
    silent("middleware of a client store", HEX, PLAIN.replace("encode", "store/middleware")),
    silent("a test", SERVER + HEX, PLAIN.replace("encode", "encode.test")),
    silent("a package below another Worker", HEX, NESTED),
    silent("a script", SERVER + HEX, PLAIN.replace("src", "scripts")),
    silent("generated code", `// @generated\n${SERVER}${HEX}`),

    silent("colour channels", hex("[red, green, blue]")),
    silent("values of unknown size", `${SERVER}export const hex = (values: number[]) => values.map((b) => b.toString(16).padStart(2, "0")).join("");`),
    silent("an unknown iterable", hex("values")),
    silent("wider numbers", hex("new Uint32Array(4)")),
    silent("wider random numbers", hex("crypto.getRandomValues(new Uint32Array(4))")),
    silent("random numbers of another object", hex("generator.getRandomValues(new Uint8Array(4))")),
    silent("a local class called Uint8Array", `class Uint8Array {} ${hex("new Uint8Array(4)")}`),
    silent("a separator", hex("new Uint8Array(4)").replace('join("")', 'join(":")')),
    silent("the default separator", hex("new Uint8Array(4)").replace('join("")', "join()")),
    silent("upper case", hex("new Uint8Array(4)", 'b.toString(16).padStart(2, "0").toUpperCase()')),
    silent("a changed byte", hex("new Uint8Array(4)", '(b ^ 1).toString(16).padStart(2, "0")')),
    silent("another value", hex("new Uint8Array(4)", 'key.toString(16).padStart(2, "0")')),
    silent("another radix", hex("new Uint8Array(4)", 'b.toString(2).padStart(2, "0")')),
    silent("another width", hex("new Uint8Array(4)", 'b.toString(16).padStart(4, "0")')),
    silent("another filler", hex("new Uint8Array(4)", 'b.toString(16).padStart(2, " ")')),
    silent("no padding", hex("new Uint8Array(4)", "b.toString(16)")),
    silent("reversed bytes", `${SERVER}[...new Uint8Array(4)].reverse().map((b) => b.toString(16).padStart(2, "0")).join("");`),
    silent("added bytes", `${SERVER}[...new Uint8Array(4), 1].map((b) => b.toString(16).padStart(2, "0")).join("");`),
    silent("Uint8Array.map, which gives numbers", `${SERVER}new Uint8Array(4).map((b) => b.toString(16).padStart(2, "0")).join("");`),

    silent("base64url without proof", chain(SAFE).replace(SERVER, "")),
    silent("base64 of text", chain("", "JSON.stringify(claims)")),
    silent("base64url of an unknown string", chain(SAFE, "input")),
    silent("a template that holds bytes", chain(SAFE, "`${String.fromCharCode(...mac)}`")),
    silent("base64url of a parameter", `${SERVER}export const url = (text: string) => btoa(text)${SAFE};`),
    silent("a private function that also gets bytes", `${SERVER}function url(text: string) { return btoa(text)${SAFE}; } url(JSON.stringify(a)); url(String.fromCharCode(...bytes));`),
    silent("a private function passed on", `${SERVER}function url(text: string) { return btoa(text)${SAFE}; } url(JSON.stringify(a)); list.map(url);`),
    silent("a private function without callers", `${SERVER}function url(text: string) { return btoa(text)${SAFE}; }`),
    silent("a parameter that is written", `${SERVER}function url(text: string) { text = input; return btoa(text)${SAFE}; } url(JSON.stringify(a));`),
    silent("another argument is text", `${SERVER}function url(name: string, text: string) { return btoa(text)${SAFE}; } url(JSON.stringify(a), input);`),
    silent("a private function that calls itself", `${SERVER}function url(text: string): string { return url(text) + btoa(text)${SAFE}; }`),
    silent("a parameter that is already base64", `${SERVER}export const safe = (base64: string) => base64${SAFE};`),
    silent("a local function that repairs another text", `${SERVER}${REPAIR.replace("(base64: string)", "(text: string)")} repair(btoa(JSON.stringify(a)));`),
    silent("text that keeps its padding", chain('.replaceAll("+", "-").replaceAll("/", "_")', 'JSON.stringify(a)')),
    ...[
      '.replace("+", "-").replaceAll("/", "_").replaceAll("=", "")',
      '.replace(/\\+/, "-").replaceAll("/", "_").replaceAll("=", "")',
      '.replaceAll("+", "-").replaceAll("/", "_").replace("=", "")',
      '.replaceAll("+", "-").replaceAll("/", "_").replace(/=$/, "")',
      '.replaceAll("+", ".").replaceAll("/", "_").replaceAll("=", "")',
      '.replaceAll("+", "-").replaceAll("a", "b").replaceAll("/", "_").replaceAll("=", "")',
      '.replaceAll("+", "-").replaceAll("+", "-").replaceAll("=", "")',
    ].map((steps) => silent(`other replacements: ${steps}`, chain(steps, '"a"'))),
    silent("a local btoa", `${SERVER}const bytes = new Uint8Array(4); function btoa(text: string) { return text; } btoa(String.fromCharCode(...bytes));`),
    silent("a local String", `${SERVER}const bytes = new Uint8Array(4); const String = wide; btoa(String.fromCharCode(...bytes));`),
    ...[
      "Array.from(bytes, (b) => String.fromCharCode(b ^ key)).join('')",
      "Array.from(bytes, (b) => String.fromCharCode(key)).join('')",
      "Array.from(bytes, (b) => String.fromCharCode(b, 0)).join('')",
      "[...bytes].reverse().map((b) => String.fromCharCode(b)).join('')",
      "String.fromCharCode(8, level, 18)",
      "String.fromCharCode(level)",
      "String.fromCharCode(0, ...bytes)",
    ].map((input) => silent(`other characters: ${input}`, encode("bytes: Uint8Array", input))),
    ...["Uint16Array", "number[]", "Uint8Array | Uint16Array"].map((type) => silent(`characters of ${type}`, encode(`bytes: ${type}`, "String.fromCharCode(...bytes)"))),
    silent("another view or bytes", encode("value: Uint16Array | ArrayBuffer", "String.fromCharCode(...(value instanceof Uint16Array ? value : new Uint8Array(value)))")),
    ...[
      "for (let i = bytes.length - 1; i >= 0; i--) text += String.fromCharCode(bytes[i]);",
      "for (let i = 1; i < bytes.length; i++) text += String.fromCharCode(bytes[i]);",
      "for (let i = 0; i < bytes.length - 1; i++) text += String.fromCharCode(bytes[i]);",
      "for (let i = 0; i < bytes.length; i += 2) text += String.fromCharCode(bytes[i]);",
      "for (let i = 0; i < bytes.length; i++) text += String.fromCharCode(bytes[0]);",
      "for (let i = 0; i < bytes.length; i += 8) text += String.fromCharCode(...bytes.subarray(i, i + 4));",
      "for (let i = 0; i <= bytes.length; i++) text += String.fromCharCode(bytes[i]);",
      "for (const b of units) text += String.fromCharCode(b);",
      "for (let i = 0; i < units.length; i++) text += String.fromCharCode(units[i]);",
      "for (const b of bytes) text += String.fromCharCode(b ^ key);",
      "for (const b of bytes) if (b !== 0) text += String.fromCharCode(b);",
      "for (const b of bytes) { if (b === 0) break; text += String.fromCharCode(b); }",
      "for (const key of keys) for (const b of bytes) text += String.fromCharCode(b);",
      "if (bytes.length > 4) for (const b of bytes) text += String.fromCharCode(b);",
      "for (const b of bytes) text += String.fromCharCode(b); for (const b of bytes) text += String.fromCharCode(b);",
      "for (const b of bytes) text += String.fromCharCode(b); log(text);",
      "for (const b of bytes) text += String.fromCharCode(b); if (text.startsWith('PK')) text = text.slice(2);",
      "for (const b of bytes) text += String.fromCharCode(b + text.length);",
    ].map((body) => silent(`another loop: ${body}`, loop(`let text = ""; ${body}`))),
    silent("a list that is reversed", loop("const parts: string[] = []; for (const b of bytes) parts.push(String.fromCharCode(b)); parts.reverse();", 'parts.join("")')),
    silent("a constant list that is reversed", loop("const parts = Array.from(bytes, (b) => String.fromCharCode(b)); parts.reverse();", 'parts.join("")')),
    silent("bytes of another encoder", hex("new Encoder().encode(text)")),
    silent("a list with two characters per byte", loop("const parts: string[] = []; for (const b of bytes) parts.push(String.fromCharCode(b), input);", 'parts.join("")')),
    silent("text before the loop has filled it", `${SERVER}let text = ""; const first = btoa(text); for (const b of new Uint8Array(4)) text += String.fromCharCode(b);`),
    silent("text that no loop fills", loop('let text = ""; for (const b of bytes) parts += String.fromCharCode(b);')),
    silent("joined with a separator", loop("", 'Array.from(bytes, (b) => String.fromCharCode(b)).join(",")')),
    silent("a collected string with other text", loop('let text = ""; for (const b of bytes) { text += String.fromCharCode(b); } text += input;')),
    silent("a collected string with a start", loop('let text = "v1"; for (const b of bytes) text += String.fromCharCode(b);')),
    silent("a string that is replaced", loop('let text = ""; for (const b of bytes) text += String.fromCharCode(b); text = input;')),
    silent("a collected list with other text", loop("const parts: string[] = []; parts.push(String.fromCharCode(1), input);", 'parts.join("")')),
    silent("an async callback", hex("new Uint8Array(4)").replace("(b)", "async (b)")),
    silent("a callback that does more", hex("new Uint8Array(4)", '{ return b.toString(16).padStart(2, "0"); log(b); }')),
    silent("from of another class", `${SERVER}List.from(new Uint8Array(4), (b) => b.toString(16).padStart(2, "0")).join("");`),
    silent("a copy by another class", hex("x").replace("[...x]", "List.from(new Uint8Array(4))")),
    silent("numbers from another class", hex("Float64Array.from(values)")),
    silent("two declarations", `${SERVER}var bytes: Uint8Array; var bytes: number[]; [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");`),
    silent("a collected string in reverse", loop('let text = ""; for (const b of bytes) text = String.fromCharCode(b) + text;')),
    silent("a string that is set once", loop('let text = ""; text = String.fromCharCode(1);')),
    silent("an empty list", loop("const parts: string[] = [];", 'parts.join("")')),
    silent("stringify of another object", chain(SAFE, "codec.stringify(claims)")),
    silent("an exported function that also gets text here", `${SERVER}export function url(text: string) { return btoa(text)${SAFE}; } url(JSON.stringify(a));`),
    silent("decoding", `${SERVER}export const bytes = Uint8Array.from(atob(text), (c) => c.charCodeAt(0));`),
  ],
  invalid: [
    reportsHex("the documented hex", DOCS.examples[0].files[0].source, PLAIN.replace("src", "src/server")),
    reportsUrl("the documented base64url", DOCS.examples[2].files[0].source),

    reportsHex("server-only", SERVER + HEX),
    reportsHex("a server action file", `"use server"; ${HEX}`),
    reportsHex("a node: import", `import { readFile } from "node:fs/promises"; ${HEX}`),
    reportsHex("next/headers", `import { cookies } from "next/headers"; ${HEX}`),
    reportsHex("a server folder in lib", HEX, PLAIN.replace("src", "lib/server")),
    reportsHex("a server folder", HEX, PLAIN.replace("src", "src/server")),
    reportsHex("a route handler", HEX, NEXT_APP.replace("src/encode", "src/app/files/[id]/route")),
    reportsHex("a pages API", HEX, NEXT_APP.replace("src", "src/pages/api")),
    reportsHex("a service account key", `${HEX} const key = account.private_key; ${PRIVATE_KEY}`),
    reportsHex("a service account grant", `${HEX} const grant = "urn:ietf:params:oauth:grant-type:jwt-bearer"; ${PRIVATE_KEY}`),
    reportsHex("window as a type", `${SERVER}${HEX} export type Page = typeof window;`),
    reportsHex("a Worker package", HEX, WORKER),
    reportsHex("a Worker with environments that keep nodejs_compat", HEX, NAMED_WORKER),
    reportsHex("a cloudflare: import", `import { env } from "cloudflare:workers"; ${HEX}`, NEXT_WORKER),

    reportsHex("spread bytes", hex("new Uint8Array(digest)")),
    reportsHex("copied bytes", hex("x").replace("[...x]", "Array.from(new Uint8Array(digest))")),
    reportsHex("some of the bytes", hex("new Uint8Array(digest).slice(0, 8)")),
    reportsHex("a view of the bytes", hex("new Uint8Array(digest).subarray(0, 8)")),
    reportsHex("made bytes", hex("Uint8Array.from(values)")),
    reportsHex("encoded text", hex("new TextEncoder().encode(text)")),
    reportsHex("random bytes", `const random = crypto.getRandomValues(new Uint8Array(8)); ${hex("random")}`),
    reportsHex("a callback with a body", hex("new Uint8Array(4)", '{ return b.toString(16).padStart(2, "0"); }')),
    reportsHex("a named converter", `${SERVER}const write = (b: number) => b.toString(16).padStart(2, "0"); [...new Uint8Array(4)].map(write).join("");`),
    reportsHex("bytes from a local function", `async function digest(): Promise<Uint8Array> { return load(); } ${hex("(await digest())")}`),

    reports("plain base64", chain(""), "base64"),
    reports("plain base64 given to a helper that does more", chain(").trim()").replace("url = btoa", "url = repair(btoa") + REPAIR.replace("base64.", "`v1.${base64}`."), "base64"),
    reports("plain base64 given to a helper with its second argument", chain(", bytes)").replace("url = btoa", "url = repair(btoa") + REPAIR, "base64"),
    reports("a mapped list", loop("", '[...bytes].map((b) => String.fromCharCode(b)).join("")'), "base64"),
    reports("a constant list", loop("const parts = Array.from(bytes, (b) => String.fromCharCode(b));", 'parts.join("")'), "base64"),
    reports("a copied list", loop("", 'Array.from(bytes).map((b) => String.fromCharCode(b)).join("")'), "base64"),
    reports("a collected string", loop('let text = ""; for (const b of bytes) text += String.fromCharCode(b);'), "base64"),
    reports("a collected list", loop("const parts: string[] = []; for (const b of bytes) parts.push(String.fromCharCode(b));", 'parts.join("")'), "base64"),
    reports("an index loop", loop('let text = ""; for (let i = 0; i < bytes.length; i++) { text += String.fromCharCode(bytes[i]!); }'), "base64"),
    reports("a loop over parts", loop("const parts: string[] = []; for (let i = 0; i < bytes.length; i += 0x80_00) parts.push(String.fromCodePoint(...bytes.subarray(i, i + 0x80_00)));", 'parts.join("")'), "base64"),
    reports("a loop over parts up to the end", loop("const parts: string[] = []; for (let i = 0; i < bytes.length; i += SIZE) parts.push(String.fromCodePoint(...bytes.subarray(i, Math.min(i + SIZE, bytes.length))));", 'parts.join("")'), "base64"),
    reports("a buffer or a view", encode("value: ArrayBuffer | DataView", "String.fromCharCode(...(value instanceof ArrayBuffer ? new Uint8Array(value) : new Uint8Array(value.buffer)))"), "base64"),
    reports("a narrowed buffer or bytes", encode("value: ArrayBuffer | Uint8Array", "String.fromCharCode(...(value instanceof Uint8Array ? value : new Uint8Array(value)))"), "base64", "new Uint8Array(bytes)"),
    reports("two kinds of bytes", loop("", "String.fromCharCode(...bytes)").replace("bytes: Uint8Array", "bytes: Uint8Array | Uint8ClampedArray"), "base64"),
    reports("a buffer or bytes", loop("", "String.fromCharCode(...new Uint8Array(bytes))").replace("bytes: Uint8Array", "bytes: ArrayBuffer | Uint8Array"), "base64", "new Uint8Array(bytes)"),

    reportsUrl("patterns in another order", chain('.replace(/=+$/u, "").replace(/\\//g, "_").replace(/[+]/g, "-")')),
    reportsUrl("only plain replacements", chain('.replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "")')),
    reportsUrl("a pattern for every padding character", chain('.replaceAll("+", "-").replaceAll("/", "_").replace(/=/g, "")')),
    reportsUrl("more work after it", chain(`${SAFE}.replaceAll("a", "b").slice(0, 8)`)),
    reportsUrl("a constant pattern", `const PADDING = /=+$/u; ${chain('.replaceAll("+", "-").replaceAll("/", "_").replace(PADDING, "")')}`),
    reportsUrl("a constant", `${SERVER}const base64 = btoa(String.fromCharCode(...new Uint8Array(4))); export const url = base64${SAFE};`),
    reportsUrl("a local repair function", chain(")").replace("url = btoa", "url = repair(btoa") + REPAIR),
    reportsText("text for a local repair function", `${SERVER}${REPAIR} export const url = repair(btoa(JSON.stringify(a)));`),
    reportsText("JSON", chain(SAFE, "JSON.stringify(claims)")),
    reportsText("a constant with JSON", `${SERVER}const text = JSON.stringify(claims); btoa(text)${SAFE};`),
    reportsText("a private function that gets text", `${SERVER}function url(text: string) { return btoa(text)${SAFE}; } url(JSON.stringify(a)); url(JSON.stringify(b));`),
    reportsText("a private arrow function", `${SERVER}const url = (text: string) => btoa(text)${SAFE}; url(JSON.stringify(a));`),
  ],
});
