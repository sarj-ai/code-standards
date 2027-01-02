import rule from "../../src/rules/require-stream-encoding.js";
import { ruleTester } from "./_tester.js";

const SPAWN = 'import { execFile, spawn } from "node:child_process"; const child = spawn("tool", []); let out = "";';
const SERVER = 'import { createServer, type IncomingMessage } from "node:http"; let out = ""; const parts = [];';

const safe = (name: string, code: string) => ({ name, code, filename: "src/tool.ts" });
const broken = (name: string, code: string) => ({ ...safe(name, code), errors: [{ messageId: "requireStreamEncoding" as const }] });

ruleTester({ lang: "ts" }).run("require-stream-encoding", rule, {
  valid: [
    safe("encoding set", `${SPAWN} child.stdout.setEncoding("utf8"); child.stdout.on("data", (d) => { out += d; });`),
    safe("encoding set through an optional stream", `${SPAWN} child.stdout?.setEncoding("utf8"); child.stdout!.on("data", (d) => { out += d; });`),
    safe("encoding set in the chain", `${SPAWN} child.stdout.setEncoding("utf8").on("data", (d) => { out += d; });`),
    safe("encoding set after the listener", `${SPAWN} child.stdout.on("data", (d) => { out += d; }); child.stdout.setEncoding("utf8");`),
    safe("encoding set after another chained call", `${SPAWN} child.stdout.on("error", log).setEncoding("utf8"); child.stdout.on("data", (d) => { out += d; });`),
    safe("encoding set over line breaks", `${SPAWN} child.stdout.setEncoding("utf8"); child\n  .stdout\n  .on("data", (d) => { out += d; });`),
    safe("encoding set in a loop", `${SPAWN} for (const s of [child.stdout, child.stderr]) s.setEncoding("utf8"); child.stdout.on("data", (d) => { out += d; });`),
    safe("encoding set on another name", `${SPAWN} const { stdout } = child; stdout.setEncoding("utf8"); child.stdout.on("data", (d) => { out += d; });`),
    safe("chunk decoded in place", `${SPAWN} child.stdout.on("data", (d) => { d = decoder.write(d); out += d; });`),
    safe("text is told from bytes", `${SPAWN} child.stdout.on("data", (d) => { if (typeof d === "string") out += d; else out += decoder.write(d); });`),
    safe("own spawn", 'import { spawn } from "./spawn"; const child = spawn("tool"); let out = ""; child.stdout.on("data", (d) => { out += d; });'),
    safe("another kind of read stream", 'let out = ""; database.createReadStream({ values: false }).on("data", (key) => { out += key; });'),
    safe("execFile sets the encoding", 'import { execFile, spawn } from "node:child_process"; const child = execFile("tool"); let out = ""; child.stdout.on("data", (d) => { out += d.toString(); });'),
    safe("bytes are joined first", `${SPAWN} const chunks = []; child.stdout.on("data", (d) => { chunks.push(d); }); child.on("close", () => { out = Buffer.concat(chunks).toString(); });`),
    safe("counts bytes", `${SPAWN} let size = 0; child.stdout.on("data", (d) => { size += d.length; });`),
    safe("passes the output on", `${SPAWN} child.stdout.on("data", (d) => { process.stdout.write(d); });`),
    safe("looks for an ASCII word", `${SPAWN} child.stdout.on("data", (d) => { if (String(d).includes("ready")) start(); });`),
    safe("hex has no split letters", `${SPAWN} child.stdout.on("data", (d) => { out += d.toString("hex"); });`),
    safe("decoder keeps the rest", `${SPAWN} const decoder = new TextDecoder(); child.stdout.on("data", (d) => { out += decoder.decode(d, { stream: true }); });`),
    safe("another event", `${SPAWN} child.stdout.on("line", (d) => { out += d; });`),
    safe("unknown stream", `${SPAWN} export function read(terminal) { terminal.on("data", (d) => { out += d; }); }`),
    safe("a string stream", `${SERVER} export async function read(reader: AsyncIterable<string>) { for await (const chunk of reader) out += chunk; }`),
    safe("request read with an encoding", `${SERVER} export async function read(req: IncomingMessage) { req.setEncoding("utf8"); for await (const chunk of req) parts.push(String(chunk)); }`),
    safe("file read with an encoding", 'import { createReadStream } from "node:fs"; let out = ""; for await (const chunk of createReadStream(path, "utf8")) out += chunk;'),
    safe("list items", `${SERVER} for (const chunk of [1, 2]) out += chunk;`),
    { ...safe("a test", `${SPAWN} child.stdout.on("data", (d) => { out += d; });`), filename: "src/tool.test.ts" },
  ],
  invalid: [
    broken("appends the chunk", `${SPAWN} child.stdout.on("data", (d) => { out += d; });`),
    broken("expression body", `${SPAWN} child.stderr.on("data", (d) => (out += d));`),
    broken("text or bytes", `${SPAWN} child.stdout.on("data", (d) => { out += typeof d === "string" ? d : d.toString("utf8"); });`),
    broken("after another chained call", `${SPAWN} child.stdout.on("error", log).on("data", (d) => { out += d; }).on("end", done);`),
    broken("a child named process", 'import { spawn } from "node:child_process"; const process = spawn("tool"); let out = ""; process.stdout.on("data", (d) => { out += d; });'),
    broken("optional stream", `${SPAWN} child.stdout?.on("data", function (d) { out += d.toString("utf8"); });`),
    broken("template", `${SPAWN} child.stdout.addListener("data", (d) => { out += \`\${d}\`; });`),
    broken("only the other stream has an encoding", `${SPAWN} child.stdout.setEncoding("utf8"); child.stderr.on("data", (d: Buffer) => { out += d.toString(); });`),
    broken("another child has an encoding", `${SPAWN} { const child = spawn("other"); child.stdout.setEncoding("utf8"); } child.stdout.on("data", (d) => { out += d; });`),
    broken("request of a server", `${SERVER} createServer((req, res) => { req.on("data", (chunk) => { out += chunk; }); });`),
    broken("response of a request", 'import https from "node:https"; https.get(url, (res) => { let out = ""; res.on("data", (chunk) => { out += chunk; }); });'),
    broken("request in a loop", `${SERVER} export async function read(req: IncomingMessage) { for await (const chunk of req) { const part = String(chunk); parts.push(part); } }`),
    broken("pushed as text", `${SERVER} export async function read(req: http.IncomingMessage) { for await (const chunk of req) parts.push(chunk.toString()); }`),
    broken("standard input", 'let out = ""; for await (const chunk of process.stdin) out += chunk;'),
    broken("file without an encoding", 'import { createReadStream } from "node:fs"; const file = createReadStream(path); let out = ""; file.on("data", (chunk) => { out += chunk; });'),
  ],
});
