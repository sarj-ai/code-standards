import rule from "../../src/rules/no-stuck-busy-flag.js";
import { ruleTester } from "./_tester.js";

const component = (body: string): string =>
  `import { useState } from "react";\ndeclare function save(): Promise<void>;\nexport function useSave() {\n  const [saving, setSaving] = useState(false);\n  ${body}\n  return saving;\n}\n`;

ruleTester().run("no-stuck-busy-flag", rule, {
  valid: [
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); try { await save(); } finally { setSaving(false); } };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await save().catch(() => undefined); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); try { await save(); } catch { return; } setSaving(false); };") },
    { filename: "src/save.tsx", code: `${component("const run = async () => { setSaving(true); await settle(); setSaving(false); };")}async function settle() { try { await save(); } catch { return; } }\n` },
    { filename: "src/save.tsx", code: "declare function save(): Promise<void>;\nexport async function run(setSaving: (value: boolean) => void) { setSaving(true); await save(); setSaving(false); }\n" },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => setTimeout(resolve, 800)); setSaving(false); };") },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => { setTimeout(resolve, 800); }); setSaving(false); };") },
  ],
  invalid: [
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve) => setTimeout(resolve, 800)); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await new Promise((resolve, reject) => setTimeout(reject, 800)); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { setSaving(true); await save(); setSaving(false); };"), errors: [{ messageId: "stuckFlag" }] },
    { filename: "src/save.tsx", code: component("const run = async () => { try { setSaving(true); await save(); setSaving(false); } catch (error) { throw error; } };"), errors: [{ messageId: "stuckFlag" }] },
  ],
});
