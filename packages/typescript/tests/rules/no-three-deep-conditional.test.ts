import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-three-deep-conditional.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const choice = "busy ? <p>Loading</p> : failed ? <p>Retry</p> : ready ? <List /> : null";
const view = `const view = ${choice};`;
const error = { messageId: "noThreeDeepConditional" };

ruleTester({ lang: "tsx" }).run("no-three-deep-conditional", rule, {
  valid: [
    { name: "two levels", code: "const view = busy ? <p>Loading</p> : failed ? <p>Retry</p> : null;" },
    { name: "three choices but two levels", code: "const view = ready ? saved ? <p>Saved</p> : null : failed ? <p>Retry</p> : null;" },
    { name: "compact lookup", code: "const icon = busy ? 'spinner' : playing ? 'pause' : failed ? 'retry' : 'play';" },
    { name: "icons and one label", code: "const view = busy ? <p>Loading</p> : failed ? <Retry /> : ready ? <List /> : null;" },
    { name: "whitespace and comments", code: "const view = busy ? <p>Loading</p> : failed ? <p>  </p> : ready ? <>{/* note */}</> : null;" },
    { name: "decision in a test", code: "const view = (busy ? waiting : failed) ? <p>Retry</p> : ready ? <p>List</p> : null;" },
    { name: "independent child", code: "const view = open ? <div>{busy ? <p>Loading</p> : failed ? <p>Retry</p> : null}</div> : null;" },
    { name: "independent prop", code: "const view = open ? <Pane body={busy ? <p>Loading</p> : failed ? <p>Retry</p> : null} /> : null;" },
    { name: "call argument", code: "const view = open ? wrap(busy ? <p>Loading</p> : failed ? <p>Retry</p> : null) : null;" },
    { name: "generated header", code: `// @generated\n${view}` },
    { name: "generated path", filename: "src/view.gen.tsx", code: view },
    { name: "test", filename: "src/view.spec.tsx", code: view },
    { name: "fixture", filename: "src/fixtures/view.tsx", code: view },
    { name: "story", filename: "src/view.stories.tsx", code: view },
    { name: "documentation", filename: "docs/view.tsx", code: view },
  ],
  invalid: [
    { name: "two views in a fallback chain", code: view, errors: [{ ...error, column: 14, endColumn: 18 }] },
    { name: "nested true branches", code: "const view = ready ? (saved ? (sent ? <>{title}</> : <div><Retry /></div>) : null) : null;", errors: [error] },
    { name: "one report through type wrappers", code: `const view = open ? ((${choice}) as View) : <p>Closed</p>;`, errors: [error] },
    { name: "two independent chains", code: `const view = <>{${choice}}{${choice}}</>;`, errors: [error, error] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-three-deep-conditional"])).resolves.toBeGreaterThan(0);
});
