import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-disclosure-state.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const PANEL = "{open ? <Panel /> : null}";
const TOGGLE = "onClick={() => setOpen(!open)}";

const ERRORS = [{ messageId: "missingState" }];

function component(jsx: string, before = ""): string {
  return `import { useCallback, useState } from "react"; function Row({ rows, row, children, title }) { const [open, setOpen] = useState(false); const [openId, setOpenId] = useState(null); ${before} return <div>${jsx}</div>; }`;
}

function reported(name: string, code: string) {
  return { name, code, errors: ERRORS };
}

function controlled(props: string, jsx: string): string {
  return `function Row({ ${props} }) { return <li>${jsx}{open ? <Detail /> : null}</li>; }`;
}

ruleTester({ lang: "tsx" }).run("require-disclosure-state", rule, {
  valid: [
    ...["aria-expanded={open}", "aria-pressed={open}", "aria-checked={open}", "aria-selected={open}", "aria-current={open}", "aria-labelledby=\"label\""]
      .map((attribute) => ({ name: `a native button with ${attribute}`, code: component(`<button ${attribute} ${TOGGLE}>Rows</button>${PANEL}`) })),
    ...["active={open}", "label={open ? \"Hide\" : \"Show\"}", "{...props}", "asChild", "render={<a />}", "role=\"switch\"", "role={role}", "aria-hidden"]
      .map((attribute) => ({ name: `a button with ${attribute}`, code: component(`<Button ${attribute} ${TOGGLE}>Rows</Button>${PANEL}`) })),
    { name: "a hidden ancestor", code: component(`<div aria-hidden><button ${TOGGLE}>Rows</button></div>${PANEL}`) },
    { name: "a component that hands its props to the button", code: component(`<Trigger asChild><button ${TOGGLE}>Rows</button></Trigger><Menu trigger={<button ${TOGGLE}>Rows</button>} /><Menu render={<button ${TOGGLE}>Rows</button>} />${PANEL}`) },
    { name: "another component", code: component(`<AccordionTrigger ${TOGGLE}>Rows</AccordionTrigger><form.button ${TOGGLE}>Rows</form.button><motion.div ${TOGGLE}>Rows</motion.div>${PANEL}`) },
    { name: "a changing label", code: component(`<button ${TOGGLE}>{open ? "Hide" : "Show"} rows</button>${PANEL}`) },
    { name: "a changing translated label", code: component(`<button ${TOGGLE}><span>{t(open ? "hide" : "show")}</span></button><button ${TOGGLE}>{\`\${open ? "Hide" : "Show"} rows\`}</button>${PANEL}`) },
    { name: "a changing label in a constant", code: component(`<button ${TOGGLE}>{label}</button>${PANEL}`, "const label = open ? t.hide : t.show;") },
    { name: "a changing label inside elements", code: component(`<button ${TOGGLE}>{open ? <><Up /> Hide</> : <span>Show</span>}</button><button ${TOGGLE}>{open && <span>Hide</span>}{!open && <span>Show</span>}</button><button ${TOGGLE}>{open ? <Up aria-label="Hide" /> : <Down aria-label="Show" />}</button><button ${TOGGLE}>{open ? <b>{hide}</b> : show}</button><button ${TOGGLE}>{open || busy ? "Hide" : "Show"}</button><button ${TOGGLE}>{open && ready ? "Hide" : "Show"}</button><button ${TOGGLE}><Name open={open}>{nameOf(open)}</Name></button>${PANEL}`) },
    ...["aria-label", "title", "children"].map((name) => ({ name: `a changing ${name}`, code: component(`<button ${name}={open ? "Hide" : "Show"} ${TOGGLE} />${PANEL}`) })),
    ...["alt", "label", "text", "i18nKey", "defaultMessage", "en"].map((name) => ({ name: `a component with a changing ${name}`, code: component(`<button ${TOGGLE}><Text ${name}={open ? "hide" : "show"} /></button>${PANEL}`) })),
    { name: "a changing picture and icon label", code: component(`<button ${TOGGLE}><img alt={open ? "Hide" : "Show"} /></button><button ${TOGGLE}><Icon aria-label={open ? "Hide" : "Show"} /></button><button ${TOGGLE}><Icon title={open ? "Hide" : "Show"} /></button>${PANEL}`) },
    { name: "a component inside the button that gets the state", code: component(`<button ${TOGGLE}><ToggleLabel open={open} /></button>${PANEL}`) },
    { name: "a tooltip with changing words around the button", code: component(`<Tooltip label={open ? "Hide" : "Show"}><button ${TOGGLE}><Icon /></button></Tooltip>${PANEL}`) },
    { name: "a changing label under another condition", code: component(`<button ${TOGGLE}>{!compact && <span>{open ? "Hide" : "Show"}</span>}</button><button ${TOGGLE}>{rows.length > 0 ? open ? "Hide" : "Show" : "No rows"}</button><button aria-label={compact ? open ? "Hide" : "Show" : undefined} ${TOGGLE}>Rows</button>${PANEL}`) },
    { name: "a changing label beside the same word for another reason", code: component(`<button ${TOGGLE}>{busy ? "Show" : open ? "Hide" : "Show"}</button><button ${TOGGLE}>{ready ? open ? "Hide" : "Show" : "Show"}</button>${PANEL}`) },
    { name: "a button that is disabled in one state", code: component(`<button disabled={open} ${TOGGLE}>Rows</button><button disabled={busy || open} ${TOGGLE}>Rows</button>${PANEL}`) },
    { name: "a modal dialog in a wrapper, in parts or native", code: component(`<button ${TOGGLE}>Rows</button>{open && <Suspense fallback={null}><SettingsDialog /></Suspense>}{open && <Portal><EditModal /></Portal>}{open && <Suspense fallback={<Spinner />}><EditModal /></Suspense>}{open && <ErrorBoundary><EditModal /></ErrorBoundary>}{open && <Dialog.Root />}{open && <dialog />}{open && <div aria-modal />}`) },
    { name: "a plain toggle prop beside another handler for the content", code: controlled("done, open, onToggle, onExpand", "<button onClick={onToggle}>{done ? \"Undo\" : \"Done\"}</button>") },
    { name: "a condition that sets another value", code: component(`<button onClick={() => setOpen(open ? false : ready)}>Rows</button><button onClick={() => setOpen(open ? null : true)}>Rows</button><button onClick={() => setOpen(ready ? false : true)}>Rows</button>${PANEL}`) },
    { name: "a label made by statements", code: component(`<button ${TOGGLE}>{label}</button>${PANEL}`, "let label = \"Show\"; if (open) label = \"Hide\";") },
    { name: "a label from a destructured value", code: component(`<button ${TOGGLE}>{label}</button>${PANEL}`, "const { label } = open ? OPEN : CLOSED;") },
    { name: "a label from a local function", code: component(`<button ${TOGGLE}>{label()}</button><button ${TOGGLE}>{word()}</button>${PANEL}`, "function label() { return open ? \"Hide\" : \"Show\"; } const word = () => label();") },
    { name: "a modal dialog", code: component(`<button ${TOGGLE}>Rows</button>{open ? <SettingsDialog /> : null}{open ? <EditModal /> : null}{open && <div className="backdrop"><section role="dialog" aria-modal="true" /></div>}`) },
    { name: "a button that only opens or only closes", code: component(`<button onClick={() => setOpen(true)}>Rows</button><button onClick={() => setOpen(false)}>Close</button><button onClick={() => setOpen(!ready)}>Rows</button><button onClick={() => setOpen((old) => !rows)}>Rows</button>${PANEL}`) },
    { name: "a button inside the content", code: component(`{open && <div><button ${TOGGLE}>Close</button></div>}${PANEL}`) },
    { name: "two views that swap", code: component(`<button ${TOGGLE}>Edit</button>{open ? <Form /> : <Text />}`) },
    { name: "two views that swap in two conditions", code: component(`<button ${TOGGLE}>Edit</button>{open && <Form />}{!open && <Text />}`) },
    { name: "a state that is only passed on", code: component(`<button ${TOGGLE}>Rows</button><Panel icon={open ? <Up /> : null} open={open} />`) },
    { name: "a condition that shows no JSX, or may hold while closed", code: component(`<button ${TOGGLE}>Rows</button>{open && count}{(open || pinned) && <Panel />}{open === mode && <Panel />}{ready && <Panel />}`) },
    { name: "a condition only inside the button", code: component(`<button ${TOGGLE}>Rows {open && <Up />}</button>`) },
    { name: "a condition of another component", code: `${component(`<button ${TOGGLE}>Rows</button>`)} function Other({ open }) { return <div>${PANEL}</div>; }` },
    { name: "content for another id", code: component("<button onClick={() => setOpenId(openId === row.id ? null : row.id)}>Rows</button>{openId === \"help\" && <Help />}{openId === row.parent && <Help />}") },
    { name: "an id that a click only sets or swaps", code: component("<button onClick={() => setOpenId(openId === row.id ? row.next : row.id)}>Rows</button><button onClick={() => setOpenId(openId === row.id ? null : row.next)}>Rows</button><button onClick={() => setOpenId(openId > row.id ? null : row.id)}>Rows</button>{openId === row.id && <Panel />}") },
    { name: "a toggle in a nested callback", code: component(`<button onClick={() => onSave(() => setOpen(!open))}>Save</button>${PANEL}`) },
    { name: "a tick on another button", code: component("<button onClick={() => setIds(ids.includes(row.id) ? ids.filter((id) => id !== row.id) : [...ids, row.id])}>Pick</button><Button>{ids.includes(row.id) && <Tick />}</Button>", "const [ids, setIds] = useState([]);") },
    { name: "a set with another key, or that is only added to", code: component("<button onClick={() => { const next = new Set(ids); next.delete(row.id); next.add(row.next); setIds(next); }}>Rows</button><button onClick={() => { setIds((old) => { const next = new Set(old); next.delete(row.key); next.add(row.key); return next; }); }}>Rows</button><button onClick={() => { setIds((old) => ({ ...old, [row.id]: !old[row.next] })); }}>Rows</button><button onClick={() => { setIds((old) => ({ ...old, [row.id]: false })); }}>Rows</button>{ids.has(row.id) && <Panel />}{ids.has(row.next) && <Panel />}{ids[row.id] && <Panel />}", "const [ids, setIds] = useState(new Set());") },
    { name: "another setter beside a changed set", code: component("<button onClick={() => { const next = new Set(ids); if (!next.delete(row.id)) next.add(row.id); setIds(next); setOpenId(row.next); setOpen(true); }}>Rows</button>{open && <Saving />}{openId === row.id && <Panel />}", "const [ids, setIds] = useState(new Set());") },
    { name: "two views that swap by an id", code: component("<button onClick={() => setOpenId(openId === row.id ? null : row.id)}>Edit</button>{openId === row.id && <Form />}{openId !== row.id && <Text />}") },
    { name: "a toggle prop for something else", code: controlled("open, starred, onToggleStar", "<button onClick={onToggleStar}>Star</button>{starred && <Star />}") },
    { name: "a prop that is not a toggle, or a state that is not named as one", code: `${controlled("open, onSave", "<button onClick={onSave}>Save</button><button onClick={() => onSave(!ready)}>Save</button>")} function Other({ note, onToggle }) { return <li><button onClick={onToggle}>Mute</button>{note ? <Note /> : null}</li>; }` },
    { name: "a toggle that is no prop", code: `import { onToggle } from "./toggle"; ${controlled("open", "<button onClick={onToggle}>Rows</button>")}` },
    { name: "a controlled row with a state", code: controlled("open, onToggle", "<button aria-expanded={open} onClick={onToggle}>Rows</button>") },
    { name: "constants that name each other and read the state", code: component(`<button ${TOGGLE}>{first}</button>${PANEL}`, "const first = useCallback(() => [open, second()], [open]); const second = useCallback(() => [open, first()], [open]);") },
    { name: "a test file", filename: "src/row.test.tsx", code: component(`<button ${TOGGLE}>Rows</button>${PANEL}`) },
  ],
  invalid: [
    reported("a ternary with null", component(`<button ${TOGGLE}>Rows</button>${PANEL}`)),
    reported("an updater, `&&` and a shared Button", component("<Button onClick={() => setOpen((value) => !value)}>Rows</Button>{open && <Panel />}")),
    reported("an updater with a body, an animated button and a presence", component("<motion.button onClick={() => { setOpen((value) => { return !value; }); }}>Rows</motion.button><AnimatePresence>{open && ready && rows.map((item) => <Item key={item} />)}</AnimatePresence>")),
    reported("a local handler that calls another one", component(`<button onClick={press}>Rows</button>${PANEL}`, "function toggle() { setOpen(!open); } const press = useCallback(() => { track(); toggle(); }, []);")),
    reported("a changing icon, arrow and class", component(`<button className={open ? "a" : "b"} role="button" ${TOGGLE}><Icon name={open ? "up" : "down"} />{open ? <Up /> : <Down />}{open ? "▲" : "▼"}{open && <i aria-hidden>Open</i>}{ready ? "Rows" : title}</button>${PANEL}`)),
    reported("a hidden word that changes", component(`<button aria-label="Rows" ${TOGGLE}><span aria-hidden>{open ? "less" : "more"}</span></button>${PANEL}`)),
    reported("a tooltip with the same words", component(`<Tooltip label="Rows"><button ${TOGGLE}><Icon /></button></Tooltip>${PANEL}`)),
    reported("a parent that is no tooltip", component(`<Cell label={open ? "Hide" : "Show"}><button ${TOGGLE}><Icon /></button></Cell>${PANEL}`)),
    reported("a label that only another value changes", component(`<button ${TOGGLE}>{compact ? "Rows" : "All rows"}{compact && <b>{title}</b>}</button>${PANEL}`)),
    reported("a button that is disabled for another reason", component(`<button disabled={busy} ${TOGGLE}>Rows</button>${PANEL}`)),
    reported("a button that is disabled for a part of one state", component(`<button disabled={open && busy} ${TOGGLE}>Rows</button>${PANEL}`)),
    reported("a plain toggle prop beside a handler that opens something else", controlled("open, onToggle, onOpenProfile", "<button onClick={onToggle}>Rows</button>")),
    reported("content that is not modal", component(`<button ${TOGGLE}>Rows</button>{open && <div aria-modal="false"><p>Rows</p></div>}`)),
    reported("content in a wrapper", component(`<button ${TOGGLE}>Rows</button>{open && <Suspense fallback={null}><Panel /></Suspense>}`)),
    reported("a negation in a condition", component(`<button onClick={() => setOpen(open ? false : true)}>Rows</button>${PANEL}`)),
    reported("a plain toggle prop beside a handler that removes the row", controlled("open, onToggle, onHide", "<button onClick={onToggle}>Rows</button>")),
    reported("a toggle prop for the content beside another handler", "function Row({ detailsOpen, onToggleDetails, onExpand }) { return <li><button onClick={onToggleDetails}>Rows</button>{detailsOpen && <Detail />}</li>; }"),
    reported("a word from a long chain of constants", component(`<button ${TOGGLE}>{a40}</button>${PANEL}`, `const a0 = rows.length; ${Array.from({ length: 40 }, (_, index) => `const a${String(index + 1)} = a${String(index)} + a${String(index)};`).join(" ")}`)),
    reported("children", component(`<button ${TOGGLE}>{title}</button>{open ? children : null}`)),
    reported("a condition in a constant", component(`<button ${TOGGLE}>Rows</button>{shown ? <Panel /> : null}`, "const shown = open && ready;")),
    reported("a state that hides", component("<button onClick={() => setOpen(!open)}>Rows</button>{open ? null : <Panel />}")),
    reported("a negated condition", component(`<button ${TOGGLE}>Rows</button>{!open && <Panel />}`)),
    reported("a button passed to a page header", component(`<Header actions={<button ${TOGGLE}>Rows</button>} />${PANEL}`)),
    reported("an id", component("<button onClick={() => setOpenId(openId === row.id ? null : row.id)}>Rows</button>{openId === row.id && <Panel />}")),
    reported("an id with the sides swapped", component("<button onClick={() => setOpenId((id) => row.id !== id ? row.id : \"\")}>Rows</button>{row.id !== openId ? null : <Panel />}")),
    reported("an id that a local function takes", component("{rows.map((item) => <button onClick={() => toggle(item.id)}>{item.name}{openId === item.id && <Panel />}</button>)}{rows.map((item) => openId === item.id && <Panel />)}", "const toggle = (id) => { const isOpen = openId === id; setOpenId(isOpen ? null : id); };")),
    reported("an equal label in both states", component(`<button aria-label={open ? t("rows") : t("rows")} ${TOGGLE}>{open ? "Hide" : "Show"}</button>${PANEL}`)),
    reported("words that only one state adds", component(`<button ${TOGGLE}>{title}{!open && ready ? <span>Not saved</span> : null}</button>${PANEL}`)),
    reported("a name that disappears", component(`<button ${TOGGLE}><Icon />{open && <span>Collapse</span>}</button>${PANEL}`)),
    reported("a word that depends on something else", component("<button onClick={() => setOpenId(openId === row.id ? null : row.id)}>{openId > row.id ? \"Done\" : \"Next\"}</button>{openId === row.id && <Panel />}")),
    reported("choices that share one form", component("{rows.map((row) => <Button variant={openId === row.id ? \"on\" : \"off\"} onClick={() => setOpenId(openId === row.id ? null : row.id)}>{row.name}</Button>)}{openId ? <Form /> : null}")),
    reported("content for any id", component("<button onClick={() => setOpenId(openId === row.id ? null : row.id)}>Rows</button>{openId !== null && <Panel />}")),
    reported("a set", component("<button onClick={() => toggle(row)}>Rows</button>{shown ? <Panel /> : null}", "const [ids, setIds] = useState(new Set()); const shown = ids.has(row.id); const toggle = (item) => { setIds((old) => { const next = new Set(old); if (next.has(item.id)) next.delete(item.id); else next.add(item.id); return next; }); };")),
    reported("a set that the handler copies", component("<button onClick={() => { const next = new Set(ids); if (!next.delete(row.id)) next.add(row.id); setIds(next); }}>Rows</button>{ids.has(row.id) && <Panel />}", "const [ids, setIds] = useState(new Set());")),
    reported("a list of ids", component("<button onClick={() => setIds((old) => old.includes(row.id) ? old.filter((id) => id !== row.id) : [...old, row.id])}>Rows</button>{ids.includes(row.id) && <Panel />}", "const [ids, setIds] = useState([]);")),
    reported("a record with a default", component("<button onClick={() => setIds((old) => ({ ...old, [row.id]: !old[row.id] }))}>Rows</button>{(ids[row.id] ?? true) && <Panel />}", "const [ids, setIds] = useState({});")),
    reported("a group inside an open group", component("{!ids.has(row.group) && <div><button onClick={() => toggle(row.id)}>Rows</button>{!ids.has(row.id) && <Panel />}</div>}", "const [ids, setIds] = useState(new Set()); const toggle = (id) => setIds((old) => { const next = new Set(old); if (next.has(id)) next.delete(id); else next.add(id); return next; });")),
    reported("a controlled row", controlled("open, onToggle", "<Button onClick={onToggle}>Rows</Button>")),
    reported("a controlled row with a call", controlled("open, id, toggle", "<Button onClick={() => { toggle(id); }}>Rows</Button>")),
    reported("a controlled state with a longer name", "function Row({ detailsOpen, onToggleDetails }) { return <li><button onClick={onToggleDetails}>Rows</button>{detailsOpen && <Detail />}</li>; }"),
    reported("a toggle prop that repeats the state", controlled("open, onToggleOpen", "<button onClick={onToggleOpen}>Rows</button>")),
    reported("a fragment", component(`<button ${TOGGLE}>Rows</button>{open ? <>{rows}</> : null}`)),
    reported("a dialog inside the content", component(`<button ${TOGGLE}>Rows</button>{open ? <Panel><EditDialog /></Panel> : null}`)),
    reported("a hidden word beside the name", component(`<button ${TOGGLE}>{title}<span aria-hidden>{open ? "less" : "more"}</span></button>${PANEL}`)),
    reported("looks and handlers that change", component(`<Button variant={open ? "on" : "off"} className={open ? "a" : "b"} onHover={() => log(open)} ${TOGGLE}>Rows<Badge color={open ? "red" : "blue"} /></Button>${PANEL}`)),
    reported("a controlled state that is negated", controlled("open, onOpenChange", "<Button onClick={() => onOpenChange(!open)}>Rows</Button>")),
    reported("content in a call", component(`<button ${TOGGLE}>Rows</button>{open ? createPortal(<Panel />, document.body) : null}`)),
    reported("constants that name each other", component(`<button ${TOGGLE}>{first}</button>${PANEL}`, "const first = useCallback(() => second(), []); const second = useCallback(() => first(), []);")),
    reported("a state from a custom hook", `function Row() { const { open, setOpen } = useDisclosure(); return <div><button ${TOGGLE}>Rows</button>${PANEL}</div>; }`),
    reported("a changing icon in a constant", component(`<button ${TOGGLE}>Rows {icon}</button>${PANEL}`, "const icon = open ? <Up /> : <Down />;")),
    reported("a native drawing that changes", component(`<button ${TOGGLE}>Rows<svg><path d={open ? "M1 2" : "M2 1"} /></svg></button>${PANEL}`)),
    reported("a constant that names itself", component(`<button ${TOGGLE}>Rows</button>{shown && <Panel />}`, "const shown = shown && open;")),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-disclosure-state"])).resolves.toBeGreaterThan(0);
});
