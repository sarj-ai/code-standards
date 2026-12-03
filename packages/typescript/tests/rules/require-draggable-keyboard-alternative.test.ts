import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-draggable-keyboard-alternative.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const inFile = (code: string, extra = {}) => ({ filename: "src/columns.tsx", code, ...extra });
const missing = [{ messageId: "requireDraggableKeyboardAlternative" }];

ruleTester({ lang: "tsx" }).run("require-draggable-keyboard-alternative", rule, {
  valid: [
    inFile("function Row() { return <li draggable onKeyDown={(e) => reorder(e)} onDragStart={start}>x</li>; }"),
    inFile("function Row() { return <li><span draggable onDragStart={start} /><button onClick={up} aria-label=\"Move column up\" /></li>; }"),
    inFile("function Row() { return <li><span draggable /><button onClick={onMoveDown}>v</button></li>; }"),
    inFile("function Row() { return <li><span draggable /><button>Move down</button></li>; }"),
    inFile("function Row() { return <li draggable={false} />; }"),
    inFile("function Row() { return <li draggable=\"false\" />; }"),
    inFile("function Row() { return <li onKeyDown={reorder}><p draggable /></li>; }"),
    inFile("function Row() { return <li draggable {...keyboardProps} />; }"),
    inFile("const Row = memo(function Row() { return <li draggable onKeyDown={k} />; });"),
    inFile("function Row() { return <li draggable onKeyDown={k} />; }\nfunction Other() { return <p />; }"),
    inFile("function Row() { return <li draggable />; }", { filename: "src/columns.test.tsx" }),
    inFile("function Row() { return <li>{[1].map((id) => <i key={id} />)}</li>; }"),
  ],
  invalid: [
    inFile("function Row() { return <li draggable onDragStart={start}>x</li>; }", { errors: missing }),
    inFile("function Row() { return <li draggable={true} onDragStart={start}>x</li>; }", { errors: missing }),
    inFile("function Row() { return <li draggable=\"true\" onDrop={drop}>x</li>; }", { errors: missing }),
    inFile("function Row({ on }) { return <li draggable={on}>x</li>; }", { errors: missing }),
    inFile("const Row = () => <li draggable />;", { errors: missing }),
    inFile("const Row = memo(() => <li draggable />);", { errors: missing }),
    inFile("function Row() { return <li draggable onDragStart={start} />; }\nfunction Other() { return <li onKeyDown={k} />; }", { errors: missing }),
    inFile("function Row() { return <li><p draggable /><p onKeyUp={handle} /></li>; }", { errors: missing }),
    inFile("function Row() { return <li><input onKeyDown={submitOnEnter} /><p draggable /></li>; }", { errors: missing }),
    inFile("function Row() { return <Item draggable />; }", { errors: missing }),
    inFile("function Row() { return <><p draggable /><p draggable /></>; }", { errors: [...missing, ...missing] }),
    inFile("function Row() { return <li draggable>{items.map((i) => <b key={i} onClick={click}>Remove</b>)}</li>; }", { errors: missing }),
    inFile("export default function Row() { const item = () => <li draggable />; return item(); }", { errors: missing }),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-draggable-keyboard-alternative"])).resolves.toBeGreaterThan(0);
});
