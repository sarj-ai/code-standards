import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-renamed-default-import.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-renamed-default-import-"));
mkdirSync(join(root, "src"));
writeFileSync(join(root, "src/serialize.ts"), "export default function serializesState(state: string): string {\n  return state;\n}\n");
writeFileSync(join(root, "src/values.ts"), "const limit = 3;\nexport default limit;\n");
const at = (path: string): string => join(root, path);

ruleTester({ cwd: root }).run("no-renamed-default-import", rule, {
  valid: [
    { filename: at("src/main.ts"), code: "import serializesState from './serialize';\nserializesState('ready');\n" },
    { filename: at("src/main.ts"), code: "import maximum from './values';\nexport const value = maximum;\n" },
    { filename: at("src/main.ts"), code: "import type serializeState from './serialize';\n" },
  ],
  invalid: [
    { filename: at("src/main.ts"), code: "import serializeState from './serialize.js';\nserializeState('ready');\n", errors: [{ messageId: "renamedDefault" }] },
  ],
});
