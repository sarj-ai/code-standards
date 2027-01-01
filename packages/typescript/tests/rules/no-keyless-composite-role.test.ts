import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-keyless-composite-role.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const TAB = "<button role=\"tab\" onClick={() => go(item)}>{item}</button>";
const ITEM = "<button role=\"menuitem\" onClick={() => go(item)}>{item}</button>";

function each(item: string): string {
  return `{items.map((item) => ${item})}`;
}

function component(jsx: string, before = "", top = ""): string {
  return `import { useCallback, useRef } from "react"; import { other } from "./other"; ${top} function View({ items, go, close, props, outer }) { ${before} return ${jsx}; }`;
}

function tabs(attributes = "", item = TAB, before = "", top = ""): string {
  return component(`<div role="tablist" ${attributes}>${each(item)}</div>`, before, top);
}

function menu(item = ITEM, before = ""): string {
  return component(`<div role="menu">${each(item)}</div>`, before);
}

function around(open: string, end: string): string {
  return component(`${open}<div role="tablist">${each(TAB)}</div>${end}`);
}

function keys(body: string): string {
  return tabs(`onKeyDown={(event) => { ${body} }}`);
}

function silent(name: string, codes: readonly string[]) {
  return codes.map((code, index) => ({ name: `${name} (${index + 1})`, code }));
}

function reported(name: string, codes: readonly string[], messageId = "tablist") {
  return silent(name, codes).map((test) => ({ ...test, errors: [{ messageId }] }));
}

ruleTester({ lang: "tsx" }).run("no-keyless-composite-role", rule, {
  valid: [
    ...silent("an element that is given away", ["const node = row.current; if (node === null) return; attach(node);", "attach(row.current!);", "attach([row]);", "attach(row.current);", "const held = { row };"].map((code) => tabs("ref={row}", TAB, `const row = useRef<HTMLDivElement>(null); other(() => { ${code} });`))),
    ...silent("an element that a callback ref gives away", [tabs("ref={(node) => { attach(node); }}"), tabs("ref={(node) => { held.current = node; }}")]),
    ...silent("an element that another component gets", [component(`<><div role="tablist" ref={row}>${each(TAB)}</div><ArrowKeys target={row} /></>`, "const row = useRef(null);")]),
    ...silent("a custom element brings its keys", [around("<tab-container>", "</tab-container>"), component(`<details-menu role="menu">${each(ITEM)}</details-menu>`)]),
    ...silent("keys that a destructured event hands on", [tabs("onKeyDown={({ key }) => go(key)}"), tabs("onKeyDown={({ ...event }) => go(event)}"), tabs("onKeyDown={({ key }) => { if (key === NEXT) go(1); }}")]),
    ...silent("keys that are not written out", ["switch (event.keyCode) { case 37: go(1); }", "switch (event.key) { case KEYS.LEFT: go(1); }", "if ([LEFT, RIGHT].includes(event.key)) go(1);", "if ([37, 39].includes(event.keyCode)) go(1);"].map(keys)),
    ...silent("a hook or a wrapper that brings the keys", [tabs("", TAB, "useListNavigation();"), around("<Slot onKeyDown={other}>", "</Slot>"), around("<KeyboardNav>", "</KeyboardNav>"), around("<FloatingList>", "</FloatingList>")]),
    ...silent("other groups", [component(`<div role="radiogroup">${each("<button role=\"radio\" onClick={go} />")}</div>`, "const text = <p role=\"tablist\" />;"), tabs("", ITEM), menu(TAB)]),
    ...silent("a group that is another component", [component(`<Bar role="tablist">${each(TAB)}</Bar>`), component(`<styles.div role="tablist">${each(TAB)}</styles.div>`), component(`<Kit.List.Bar role="tablist">${each(TAB)}</Kit.List.Bar>`)]),
    ...silent("a computed role", [component(`<div role={go ? "tablist" : undefined}>${each(TAB)}</div>`, "const text = <p role=\"tablist\" />;"), tabs("", "<button role={item.role} onClick={go} />")]),
    ...silent("a spread", [tabs("{...props}"), tabs("", "<button {...props} role=\"tab\" onClick={go} />"), tabs("", "<button role=\"tab\" onClick={go} {...props} />")]),
    ...silent("items of another file", [tabs("", "<SheetTab onClick={go} />"), tabs("", "<SheetTab role=\"tab\" onClick={go} />"), tabs("", "<Kit.Button role=\"tab\" onClick={go} />"), component(`<div role="tablist"><button role="tab" onClick={go} /><SheetTab role="tab" onClick={go} /></div>`)]),
    ...silent("tabs that are links", [tabs("", "<a role=\"tab\" href={item} onClick={go} />"), tabs("", "<Link role=\"tab\" href={item} />")]),
    ...silent("a picture of tabs or a menu", [tabs("", "<span role=\"tab\">{item}</span>"), tabs("aria-hidden"), around("<div aria-hidden=\"true\">", "</div>"), menu("<span role=\"menuitem\">{item}</span>")]),
    ...silent("one fixed item", [component("<div role=\"tablist\"><button role=\"tab\" onClick={go} /></div>"), component("<div role=\"menu\"><button role=\"menuitem\" onClick={go} /></div>")]),
    ...silent("a group that a library part owns", [around("<Tabs.List render={", "} />"), around("<Tabs.List render={() => ", "} />"), around("<Tabs.List asChild>", "</Tabs.List>"), around("<RovingFocusGroup.Root><div>", "</div></RovingFocusGroup.Root>"), around("<FocusZone><p />", "</FocusZone>"), around("<Composite><p />", "</Composite>"), around("<FocusGroup><p />", "</FocusGroup>")]),
    ...["Left", "Right", "Up", "Down"].map((side) => ({ name: `a key handler for Arrow${side}`, code: keys(`if (event.key === "Arrow${side}") go(1);`) })),
    ...silent("arrow keys elsewhere in the file", [tabs("", TAB, "", "const STEP = { ArrowLeft: -1 };"), tabs("", TAB, "", "const KEYS = [\"ArrowLeft\"];"), around("<div onKeyDown={(event) => { switch (event.key) { case \"ArrowLeft\": go(1); } }}>", "</div>")]),
    ...silent("a handler that hands the event or its key on", [
      ...["other(event);", "other(event.key);", "go(STEP[event.key]);", "const { key } = event; go(key);", "other(event.nativeEvent);", "if (event.keyCode === 37) go(1);", "if (event.which === 37) go(1);", "if (event.code === other) go(1);", "if (event.key + \"Escape\") go(1);", "if (other.includes(event.key)) go(1);", "if ([\"a\"].indexOf(event.key)) go(1);", "if (event[\"key\"].startsWith(other)) go(1);", "go(other[event]);"].map(keys),
      tabs("", "<button role=\"tab\" onClick={go} onKeyDown={other} />"),
      tabs("onKeyDown={({ key }) => go(key)}"),
      tabs("onKeyDown={outer}"),
      tabs("onKeyUpCapture={other}"),
      tabs("onKeyPress={other}"),
      around("<section onKeyDown={other}><div>", "</div></section>"),
      tabs("onKeyDown={onKeyDown}", TAB, "const onKeyDown = useCallback((event) => other(event), []);"),
    ]),
    ...silent("a listener that we can't see", [tabs("", TAB, "document.addEventListener(\"keydown\", other);"), tabs("", TAB, "useEventListener(window, \"keydown\", other);"), tabs("", TAB, "window.addEventListener(\"keyup\", (event) => other(event));")]),
    ...["useArrowFocus", "useRovingIndex", "useTabsKeys", "useFocusMove", "useHotkeys", "useKeyboard", "useListKey"].map((hook) => ({ name: `the hook ${hook}`, code: tabs("", TAB, `${hook}(items);`) })),
    ...silent("a ref that leaves the component", [tabs("ref={outer}"), tabs("ref={props.row}"), tabs("ref={row}", TAB, "const row = other();"), tabs("ref={row}", TAB, "const row = outer;"), tabs("ref={row}", TAB, "const row = useRef(null); other(row);"), tabs("ref={row}", TAB, "const row = useRef(null); other({ row });"), tabs("ref={row}", TAB, "const row = useRef(null); other(row.current);")]),
    { name: "a test", filename: "src/view.test.tsx", code: tabs() },
    { name: "a story", filename: "src/view.stories.tsx", code: tabs() },
  ],
  invalid: [
    ...reported("an element that is only read", ["row.current?.scrollTo({ left: 0 });", "if (!row.current) return;", "if (row.current === null) return;", "row.current && row.current.focus();"].map((code) => tabs("ref={row}", TAB, `const row = useRef(null); other(() => { ${code} });`))),
    ...reported("other keys of a destructured event", [tabs("onKeyDown={({ key }) => { if (key === \"Escape\") close(); }}"), keys("if (event.keyCode === 13) go(1);")]),
    ...reported("a focus trap moves no arrow keys", [tabs("", TAB, "useFocusTrap();")]),
    ...reported("a switch with a default", [keys("switch (event.key) { case \"Enter\": go(1); break; default: close(); }")]),
    ...reported("tabs without keys", [tabs(), component(`<div role={"tablist"}>${each(TAB)}</div>`), component(`<motion.div role="tablist">${each("<m.button role=\"tab\" onPointerDown={go} />")}</motion.div>`)]),
    ...reported("a menu without keys", [menu(), menu("<button role=\"menuitemradio\" onClick={go} />"), menu("<button role=\"menuitemcheckbox\" onClick={go} />"), menu("<Link role=\"menuitem\" href={item}>{item}</Link>"), menu("<a role=\"menuitem\" href={item}>{item}</a>")], "menu"),
    ...reported("shared buttons", ["Button", "IconButton", "Press"].map((name) => tabs("", `<${name} role="tab" onClick={go} />`))),
    ...["onClick", "onMouseDown", "onPointerDown", "onPress", "onSelect", "onTap"].flatMap((handler) => reported(`a tab with ${handler}`, [tabs("", `<button role="tab" ${handler}={go} />`)])),
    ...reported("two fixed tabs of which one works", [component("<div role=\"tablist\"><button role=\"tab\" onClick={go} /><span role=\"tab\" /></div>")]),
    ...reported("items in a component or a constant of the file", [tabs("", "<Tab go={go} />", "", "const Tab = ({ go }) => <button role=\"tab\" onClick={go} />;"), component("<div role=\"tablist\">{list}</div>", `const list = items.map((item) => ${TAB});`), component("<div role=\"tablist\">{draw()}</div>", `function draw() { return items.map((item) => ${TAB}); }`), tabs("", "<Branch />", "", "function Branch() { return <><button role=\"tab\" onClick={go} /><Branch /></>; }")]),
    ...reported("a roving tabindex without keys", [tabs("", "<button role=\"tab\" tabIndex={item ? 0 : -1} onClick={go} />")]),
    ...reported("an arrow that is a picture", [around("<div><Icon name=\"ArrowLeft\" />", "</div>"), tabs("", TAB, "", "import { ArrowLeft } from \"icons\"; const ICONS = { ArrowLeft };"), around("<div><Keyboard />", "</div>")]),
    ...reported("a handler that only knows other keys", [
      ...["", "if (event.key === \"Enter\") go(1);", "if (\"Enter\" !== event.key) return;", "event.stopPropagation();", "if (event.target === event.currentTarget) close();", "switch (event.key) { case \"Enter\": go(1); }", "if ([\"Enter\", \" \"].includes(event.key)) go(1);", "if ((event.key as string) === \"Enter\") go(1);", "if (event.code === \"Space\") go(1);"].map(keys),
      tabs("onKeyDown={() => close()}"),
      tabs("onKeyDown={onKeyDown}", TAB, "const onKeyDown = useCallback((event) => { if (event.key === \"Escape\") close(); }, []);"),
      around("<div onKeyDown={(event) => { if (event.key === \"Escape\") close(); }}>", "</div>"),
    ]),
    ...reported("a key handler beside the tabs", [component(`<><input onKeyDown={other} /><div role="tablist">${each(TAB)}</div></>`)]),
    ...reported("a listener for something else", [menu(ITEM, "const onKey = (event) => { if (event.key === \"Escape\") close(); }; document.addEventListener(\"keydown\", onKey);"), menu(ITEM, "document.addEventListener(\"pointerdown\", other);"), menu(ITEM, "document.addEventListener(\"keydown\");")], "menu"),
    ...reported("a ref that stays here", [tabs("ref={row}", TAB, "const row = useRef(null); row.current?.scrollTo(0, 0);"), tabs("ref={(node) => { node?.scrollIntoView(); }}")]),
    ...reported("a group in an ordinary component", [around("<Card asChild><div>", "</div></Card>"), around("<Card>", "</Card>"), around("<div aria-hidden={false}>", "</div>")]),
    { name: "each group by itself", code: component(`<div><div role="tablist">${each(TAB)}</div><div role="menu">${each(ITEM)}</div></div>`), errors: [{ messageId: "tablist" }, { messageId: "menu" }] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-keyless-composite-role"])).resolves.toBeGreaterThan(0);
});
