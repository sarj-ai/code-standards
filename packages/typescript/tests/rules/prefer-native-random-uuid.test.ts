// vitest: shared-module-graph
import rule from "../../src/rules/prefer-native-random-uuid.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

function preferNative(output: string) {
  return { messageId: "preferNative", suggestions: [{ messageId: "replaceWithNative", output }] };
}

RULE_TESTER.run("prefer-native-random-uuid", rule, {
  valid: [
    {
      name: "public no-match example",
      filename: "src/id.ts",
      code: "const id = globalThis.crypto.randomUUID();",
    },
    { code: 'import { v4 } from "other"; v4();' },
    { code: 'import { v1 } from "uuid"; v1();' },
    { code: 'import { v4 } from "uuid"; v4({ random: bytes });' },
    { code: 'import { v4 } from "uuid"; consume(v4);' },
    { code: 'export { v4 } from "uuid";' },
    { code: "const uuid = require(name); uuid.v4();" },
    { code: 'let uuid = require("uuid"); uuid.v4();' },
    { code: 'const { v7 } = require("uuid"); v7();' },
    { code: 'const { v4 } = require("other"); v4();' },
    {
      code: 'function load(require: (name: string) => { v4(): string }) { const uuid = require("uuid"); return uuid.v4(); }',
    },
    { code: "uuid.v4();" },
    { code: "globalThis.crypto.randomUUID();" },
    {
      code: 'import { v4 as makeId } from "uuid"; function f(makeId: () => string) { return makeId(); }',
    },
  ],
  invalid: [
    {
      name: "reuses an existing canonical native UUID provider",
      filename: "src/ids.ts",
      code: "import { v4, NIL } from 'uuid'; const nativeUuid = crypto.randomUUID.bind(crypto); function nativeId(): string { return nativeUuid(); } function packageId(): string { return v4(); } export function ids(): string[] { return [nativeId(), packageId(), NIL]; }",
      output: "import { NIL } from 'uuid'; const nativeUuid = crypto.randomUUID.bind(crypto); function nativeId(): string { return nativeUuid(); } function packageId(): string { return nativeUuid(); } export function ids(): string[] { return [nativeId(), packageId(), NIL]; }",
      errors: [preferNative("import { v4, NIL } from 'uuid'; const nativeUuid = crypto.randomUUID.bind(crypto); function nativeId(): string { return nativeUuid(); } function packageId(): string { return v4(); } export function ids(): string[] { return [nativeId(), packageId(), NIL]; }".replace("return v4();", "return globalThis.crypto.randomUUID();"))],
    },
    {
      name: "withholds replacement when globalThis is shadowed",
      code: "import { v4 } from 'uuid'; function run(globalThis) { return v4(); }",
      errors: [{ messageId: "preferNative", suggestions: [] }],
    },
    {
      name: "preserves comments inside the replaced call",
      code: "import { v4 } from 'uuid'; v4(/* preserve compatibility note */);",
      errors: [{ messageId: "preferNative", suggestions: [] }],
    },
    {
      name: "public match example",
      filename: "src/id.ts",
      code: "import { v4 } from 'uuid'; const id = v4();",
      errors: [preferNative("import { v4 } from 'uuid'; const id = globalThis.crypto.randomUUID();")],
    },
    {
      code: 'import { v4 } from "uuid"; v4();',
      output: null,
      errors: [preferNative('import { v4 } from "uuid"; globalThis.crypto.randomUUID();')],
    },
    {
      code: 'import { v4 as makeId } from "uuid"; makeId();',
      output: null,
      errors: [preferNative('import { v4 as makeId } from "uuid"; globalThis.crypto.randomUUID();')],
    },
    {
      code: 'import * as uuid from "uuid"; uuid.v4();',
      output: null,
      errors: [preferNative('import * as uuid from "uuid"; globalThis.crypto.randomUUID();')],
    },
    {
      code: 'const { v4: makeId } = require("uuid"); makeId();',
      output: null,
      errors: [preferNative('const { v4: makeId } = require("uuid"); globalThis.crypto.randomUUID();')],
    },
    {
      code: 'const uuid = require("uuid"); uuid.v4();',
      output: null,
      errors: [preferNative('const uuid = require("uuid"); globalThis.crypto.randomUUID();')],
    },
    {
      code: 'const uuid = require("uuid"); uuid.v4();',
      languageOptions: { globals: { require: "readonly" } },
      output: null,
      errors: [preferNative('const uuid = require("uuid"); globalThis.crypto.randomUUID();')],
    },
  ],
});
