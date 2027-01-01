/** @fileoverview prefer-buffer-encoding — the documentation and executable examples of `@sarj/prefer-buffer-encoding`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_BUFFER_ENCODING_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let `Buffer` write hex, base64 and base64url in server code.",
  rationale:
    "Node, and Workers with `nodejs_compat`, have these encodings built in. A copy that converts each byte, or repairs the output of `btoa` with three replacements, is more to read and to get wrong, and `btoa(String.fromCharCode(...bytes))` throws for large inputs.",
  remediation:
    'Write `Buffer.from(bytes).toString("hex")`, `"base64"` or `"base64url"`. If the value can be an `ArrayBuffer` or a `Uint8Array`, pass `new Uint8Array(value)`. For text, `Buffer.from(text)` encodes UTF-8, which is the same for ASCII. Other characters are written differently, so change a reader that uses `atob` to decode UTF-8 too. TypeScript knows `Buffer` through `@types/node`.',
  category: "maintainability",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "A file is reported only with proof that `Buffer` exists there: a `server-only`, `node:` or `next/headers` import, a `cloudflare:` import in a package with a Wrangler configuration, `\"use server\"`, a Next.js route handler, a `src/server/` or `lib/server/` folder, a private key of a service account, or a Worker package without a frontend framework and static assets. The folder is a convention: a client that imports such a file would need another solution. So is the private key: it keeps a file out of the browser, but a runtime such as Deno may need `Buffer` imported. Type imports and `next/server` are no proof, because client code can import them.",
    "Files with `\"use client\"`, `window`, `document`, `localStorage` or `sessionStorage` are never reported, and neither are packages whose Wrangler configuration is written in TOML, lacks `nodejs_compat` at the top level or in an environment that sets its own flags, turns it off with `no_nodejs_compat_v2`, or has a `compatibility_date` before 2024-09-23, when that flag gave no global `Buffer`. Tests, scripts and generated files are skipped.",
    "Bytes are reported when the file shows that they are bytes: a `Uint8Array`, `Uint8ClampedArray` or `Buffer` that is created, annotated or returned by a local function. Each byte must be written unchanged and in order. Other separators and loops that append hex are not reported.",
    "`btoa` is reported for a string built with `String.fromCharCode` or `String.fromCodePoint` from a spread, a callback, or one plain loop that does nothing else. For text it is reported only with the three base64url replacements, and only when it comes from `JSON.stringify`, also through a private function. Decoding with `atob` is not reported, because `Buffer` ignores invalid characters where `atob` throws.",
  ],
  examples: [
    {
      id: "converts-each-byte",
      title: "Do not convert each byte to hex",
      outcome: "match",
      files: [{
        path: "src/server/fingerprint.ts",
        source: 'export async function fingerprint(text: string) {\n  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));\n  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");\n}\n',
      }],
      focusPath: "src/server/fingerprint.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "buffer-hex",
      title: "Let `Buffer` write hex",
      outcome: "no-match",
      files: [{
        path: "src/server/fingerprint.ts",
        source: 'export async function fingerprint(text: string) {\n  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));\n  return Buffer.from(digest).toString("hex");\n}\n',
      }],
      focusPath: "src/server/fingerprint.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "repairs-btoa",
      scenarioId: "base64url",
      title: "Do not turn the output of `btoa` into base64url",
      outcome: "match",
      files: [{
        path: "src/token.ts",
        source: 'import "server-only";\n\nexport function newToken() {\n  const bytes = crypto.getRandomValues(new Uint8Array(32));\n  return btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");\n}\n',
      }],
      focusPath: "src/token.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "buffer-base64url",
      scenarioId: "base64url",
      title: "Let `Buffer` write base64url",
      outcome: "no-match",
      files: [{
        path: "src/token.ts",
        source: 'import "server-only";\n\nexport function newToken() {\n  const bytes = crypto.getRandomValues(new Uint8Array(32));\n  return Buffer.from(bytes).toString("base64url");\n}\n',
      }],
      focusPath: "src/token.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "browser-code",
      title: "The browser has no `Buffer`",
      outcome: "no-match",
      files: [{
        path: "src/new-room.ts",
        source: '"use client";\n\nexport function newRoom() {\n  const bytes = crypto.getRandomValues(new Uint8Array(8));\n  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");\n}\n',
      }],
      focusPath: "src/new-room.ts",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
