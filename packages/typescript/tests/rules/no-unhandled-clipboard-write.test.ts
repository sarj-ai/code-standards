import { join } from "node:path";
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unhandled-clipboard-write.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed, withDefaults } from "./_tester.js";

const WRITE = 'navigator.clipboard.writeText("example")';
const BUTTON = `<button onClick={async () => ${WRITE}}>Copy</button>`;
const OPTIONS = [{ components: [{ module: "@design/actions", export: "Button" }] }] as const;
const ERROR = { messageId: "noUnhandledClipboardWrite" };

ruleTester({ lang: "tsx" }).run("no-unhandled-clipboard-write", rule, withDefaults({ filename: join(FIXTURES, "copy.tsx") }, typed({
  valid: [
    `<button onClick={async () => { try { await ${WRITE}; } catch { offerManualCopy(); } }}>Copy</button>`,
    `<button onClick={() => ${WRITE}.catch(offerManualCopy)}>Copy</button>`,
    `<button onClick={() => ${WRITE}.then(onCopied, offerManualCopy)}>Copy</button>`,
    `<button onClick={async () => { ${WRITE}; }}>Copy</button>`,
    `<button onClick={() => { const later = async () => ${WRITE}; useLater(later); }}>Copy</button>`,
    `const copy = async () => ${WRITE}; <button onClick={copy}>Copy</button>`,
    `function example(navigator: Navigator) { return ${BUTTON}; }`,
    `declare function offerManualCopy(): void;
    function Action({ onClick }: { onClick: () => Promise<void> }) {
      return <button onClick={async () => {
        try { await onClick(); } catch { offerManualCopy(); }
      }}>Copy</button>;
    }
    <Action onClick={async () => ${WRITE}}>Copy</Action>`,
    `<button onClick={async () => ${WRITE}} {...props}>Copy</button>`,
    `<button onClick={async () => ${WRITE}} onClick={copy}>Copy</button>`,
    `<Menu render={${BUTTON}} />`,
    `// @generated\n${BUTTON}`,
    { code: BUTTON, settings: { sarj: { typeAware: false } } },
    { code: BUTTON, filename: join(FIXTURES, "minimal-consumer-no-lib", "copy.tsx") },
    {
      code: `import { Button } from "other-library"; <Button onClick={async () => ${WRITE}}>Copy</Button>`,
      options: OPTIONS,
    },
    {
      code: `import { Button } from "@design/actions"; <Button render={<Other />} onClick={async () => ${WRITE}}>Copy</Button>`,
      options: OPTIONS,
    },
    {
      code: `import { Button } from "@design/actions"; <Button {...props} onClick={async () => ${WRITE}}>Copy</Button>`,
      options: OPTIONS,
    },
    {
      code: `import { Button } from "@design/actions"; function dialog(Button: Component) { return <Button onClick={async () => ${WRITE}}>Copy</Button>; }`,
      options: OPTIONS,
    },
  ],
  invalid: [
    { code: BUTTON, errors: [ERROR] },
    { code: `<button onClick={() => { return ${WRITE}; }}>Copy</button>`, errors: [ERROR] },
    { code: `<button {...props} onClick={async () => ${WRITE}}>Copy</button>`, errors: [ERROR] },
    {
      code: `<button onClick={async (event) => { event.stopPropagation(); await ${WRITE}; showCopied(); }}>Copy</button>`,
      errors: [ERROR],
    },
    { code: `<button onClick={async () => { await ${WRITE}; await ${WRITE}; }}>Copy</button>`, errors: [ERROR] },
    {
      code: `import { Button as Action } from "@design/actions"; <Action onClick={async () => ${WRITE}}>Copy</Action>`,
      options: OPTIONS,
      errors: [ERROR],
    },
  ],
})));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unhandled-clipboard-write"])).resolves.toBe(2);
});
