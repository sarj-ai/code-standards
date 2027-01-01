import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-form-submit.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const component = (jsx: string): string =>
  `import { run, Input, Button } from "./ui";\nexport function Search({ onLookup, busy, api }) {\n  const [text, setText] = useState("");\n  async function send(value) { await post(value); }\n  return ${jsx};\n}`;
const pair = (handler: string, click: string, input = "input", button = "button"): string =>
  component(`<div><${input} onKeyDown={${handler}} value={text} /><${button} onClick={${click}}>Go</${button}></div>`);
const invalid = (name: string, code: string, action: string) => ({
  name,
  code,
  filename: "src/search.tsx",
  errors: [{ messageId: "preferFormSubmit", data: { action } }],
});
const valid = (name: string, code: string, filename = "src/search.tsx") => ({ name, code, filename });

ruleTester({ lang: "tsx" }).run("prefer-form-submit", rule, {
  valid: [
    valid("a form that submits once", component('<form onSubmit={submit}><input value={text} /><button type="submit">Go</button></form>')),
    valid("a handler inside a form", component('<form><div><input onKeyDown={(e) => e.key === "Enter" && send(text)} /><button onClick={() => send(text)}>Go</button></div></form>')),
    valid("a row inside a form", component('<form>{rows.map((row) => <div key={row}><input onKeyDown={(e) => e.key === "Enter" && send(row)} /><button onClick={() => send(row)}>Go</button></div>)}</form>')),
    valid("a form component around it", component('<SearchForm><input onKeyDown={(e) => e.key === "Enter" && send(text)} /><button onClick={() => send(text)}>Go</button></SearchForm>')),
    valid("a form between the two", component('<div><input onKeyDown={(e) => e.key === "Enter" && send(text)} /><form><button onClick={() => send(text)}>Go</button></form></div>')),
    valid("an outer form kept from submitting", pair('(e) => { if (e.key === "Enter") { e.preventDefault(); send(text); } }', "() => send(text)")),
    valid("a modifier shortcut", pair('(e) => { if (e.key === "Enter" && e.metaKey) send(text); }', "() => send(text)")),
    valid("no button for the action", pair('(e) => { if (e.key === "Enter") send(text); }', "() => onLookup()")),
    valid("a suggestion with other arguments", pair('(e) => { if (e.key === "Enter") send(text); }', '() => send("hours")')),
    valid("only the same state setter", pair('(e) => { if (e.key === "Enter") setText(""); }', '() => setText("")')),
    valid("only the same imported helper", pair('(e) => { if (e.key === "Enter") run(text); }', "() => run(text)")),
    valid("another key", pair('(e) => { if (e.key === "Escape") onLookup(); }', "onLookup")),
    valid("Enter or another key", pair('(e) => { if (e.key === "Enter" || e.key === ",") onLookup(); }', "onLookup")),
    valid("the action of another branch", pair('(e) => { if (e.key === "Enter") setText(""); else onLookup(); }', "onLookup")),
    valid("a text area, where Enter also adds a line", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup", "textarea")),
    valid("a checkbox", component('<div><input type="checkbox" onKeyDown={(e) => e.key === "Enter" && onLookup()} /><button onClick={onLookup}>Go</button></div>')),
    valid("a type that is not known", component('<div><input type={kind} onKeyDown={(e) => e.key === "Enter" && onLookup()} /><button onClick={onLookup}>Go</button></div>')),
    valid("a handler that a later spread may replace", component('<div><input onKeyDown={(e) => e.key === "Enter" && onLookup()} {...api} /><button onClick={onLookup}>Go</button></div>')),
    valid("a click on something that is not a button", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup", "input", "li")),
    valid("a component with no button type", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup", "input", "Chip")),
    valid("a button type that is not known", component('<div><input onKeyDown={(e) => e.key === "Enter" && onLookup()} /><Press type={kind} onClick={onLookup}>Go</Press></div>')),
    valid("a motion form around it", component('<motion.form><input onKeyDown={(e) => e.key === "Enter" && onLookup()} /><button onClick={onLookup}>Go</button></motion.form>')),
    valid("a handler by name", pair("onKey", "onLookup")),
    valid("a value read from the event", pair('(e) => { if (e.key === "Enter") send(e.currentTarget.value); }', "(e) => send(e.currentTarget.value)")),
    valid("a test file", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup"), "src/search.test.tsx"),
  ],
  invalid: [
    invalid("a short-circuit and a reference", pair('(e) => e.key === "Enter" && onLookup()', "onLookup"), "onLookup()"),
    invalid("an if and an arrow", pair('(e) => { if (e.key === "Enter") void send(text); }', "() => send( text )"), "send(text)"),
    invalid("an extra condition", pair('(e) => { if (e.key === "Enter" && !busy) onLookup(); }', "onLookup"), "onLookup()"),
    invalid("conditions before the key", pair('(e) => !busy && e.key === "Enter" && onLookup()', "onLookup"), "onLookup()"),
    invalid("the constant first", pair('(e) => { if ("Enter" === e.key) onLookup(); }', "onLookup"), "onLookup()"),
    invalid("an async handler", pair('async (e) => e.key === "Enter" && send(text)', "async () => send(text)"), "send(text)"),
    invalid("a composition guard", pair('(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) onLookup(); }', "onLookup"), "onLookup()"),
    invalid("a cancel key beside it", pair('(e) => { if (e.key === "Enter") onLookup(); if (e.key === "Escape") setText(""); }', "onLookup"), "onLookup()"),
    invalid("caught errors", pair('(e) => { if (e.key === "Enter") send(text).catch(run); }', "() => void send(text)"), "send(text)"),
    invalid("an imported wrapper around the action", pair('(e) => { if (e.key === "Enter") run(send(text), "send"); }', '() => run(send(text), "send")'), "send(text)"),
    invalid("a method", pair('(e) => { if (e.key === "Enter") api.search(text); }', "() => api.search(text)"), "api.search(text)"),
    invalid("components named like the elements", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup", "Input", "Button"), "onLookup()"),
    invalid("a motion button", pair('(e) => { if (e.key === "Enter") onLookup(); }', "onLookup", "input", "motion.button"), "onLookup()"),
    invalid("a component with the type of a button", component('<div><input onKeyDown={(e) => e.key === "Enter" && onLookup()} /><Press type="button" onClick={onLookup}>Go</Press></div>'), "onLookup()"),
    invalid("key up", component('<div><input type="search" onKeyUp={(e) => e.key === "Enter" && onLookup()} /><button onClick={onLookup}>Go</button></div>'), "onLookup()"),
    invalid("a button further out", component('<><label><input onKeyDown={(e) => e.key === "Enter" && onLookup()} /></label><p>{busy ? null : <IconButton onClick={onLookup} />}</p></>'), "onLookup()"),
    invalid("each row of a list", component('<ul>{rows.map((row) => <li key={row}><input onKeyDown={(e) => e.key === "Enter" && send(row)} /><button onClick={() => send(row)}>Go</button></li>)}</ul>'), "send(row)"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-form-submit"])).resolves.toBeGreaterThan(0);
});
