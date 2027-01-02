/** @fileoverview require-stream-encoding — the documentation and executable examples of `@sarj/require-stream-encoding`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_STREAM_ENCODING_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Set the encoding of a Node stream before its chunks are joined as text",
  rationale:
    "A Node stream hands over bytes in chunks that can end anywhere. `text += chunk` and `String(chunk)` decode each chunk alone, so a letter of two or more bytes that is split between two chunks becomes two or more `\uFFFD` characters. Nothing throws, and JSON still parses. Short English text never shows it; long Arabic text does.",
  remediation:
    "Call `stream.setEncoding(\"utf8\")` before reading: Node then keeps the unfinished bytes for the next chunk and hands over strings. Code that counts bytes with `chunk.length` counts characters afterwards. To read everything at once, use `text()` or `json()` from `node:stream/consumers`, or join the chunks with `Buffer.concat()` and decode the result.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Knows these streams: `stdout` and `stderr` of a variable initialised with `spawn()` or `fork()`, `process.stdin`, `createReadStream(path)` without options, a parameter typed `IncomingMessage`, and the first parameter of a callback given to `createServer()`, `http.get()` or `http.request()`. Other streams are not reported.",
    "Reports a chunk that is added with `+=`, or turned into text and then added with `+=` or `.push()`. Printing or searching one chunk is not reported.",
    "A `setEncoding()` call on the same stream anywhere in the file is accepted, whatever its encoding. One in another function that receives the stream is not seen. A file that sets it through another variable, such as `for (const stream of [child.stdout, child.stderr])`, is skipped.",
    "Named imports of `get`, `request` and `stdin`, listeners passed by name, and `chunks.join(\"\")` on a list of chunks are not reported, although the last one breaks letters too. A chunk that is assigned again is left alone, because it may come from a `StringDecoder`.",
    "`exec()` and `execFile()` decode the output themselves unless `encoding` is `\"buffer\"`, so their streams are not reported.",
    "Tests, stories and generated files are skipped.",
  ],
  references: [
    "https://nodejs.org/api/stream.html#readablesetencodingencoding",
    "https://nodejs.org/api/webstreams.html#utility-consumers",
  ],
  examples: [
    {
      id: "rejects-chunk-as-text",
      scenarioId: "child-output",
      title: "Each chunk is decoded alone",
      outcome: "match",
      files: [{
        path: "run.ts",
        source: `import { spawn } from "node:child_process";
import { once } from "node:events";

export async function run(command: string): Promise<string> {
  const child = spawn(command, { stdio: ["ignore", "pipe", "inherit"] });
  let output = "";
  child.stdout.on("data", (chunk) => {
    output += chunk;
  });
  await once(child, "close");
  return output;
}
`,
      }],
      focusPath: "run.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-encoding",
      scenarioId: "child-output",
      title: "Node keeps split letters together",
      outcome: "no-match",
      files: [{
        path: "run.ts",
        source: `import { spawn } from "node:child_process";
import { once } from "node:events";

export async function run(command: string): Promise<string> {
  const child = spawn(command, { stdio: ["ignore", "pipe", "inherit"] });
  let output = "";
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (chunk) => {
    output += chunk;
  });
  await once(child, "close");
  return output;
}
`,
      }],
      focusPath: "run.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
