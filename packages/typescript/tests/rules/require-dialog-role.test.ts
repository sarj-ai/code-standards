import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-dialog-role.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const STOP = "onClick={(event) => event.stopPropagation()}";
const PANEL = `<div ${STOP}><p>Text</p></div>`;
const SCRIM = "<div className=\"absolute inset-0 bg-black/50\" onClick={onClose} />";
const SHEET = "<section><p>Text</p></section>";

const ERRORS = [{ messageId: "missingRole" }];

function component(jsx: string, before = ""): string {
  return `import { useCallback, useState } from "react"; import { cn } from "./cn"; function View({ onClose, go, busy, open, props, children }) { const [shown, setShown] = useState(true); ${before} return ${jsx}; }`;
}

function around(cover = "onClick={onClose}", panel = PANEL, before = ""): string {
  return component(`<div className="fixed inset-0" ${cover}>${panel}</div>`, before);
}

function container(layers: string, attributes = "className=\"fixed inset-0\""): string {
  return component(`<div ${attributes}>${layers}</div>`);
}

function fragment(scrim: string, panel = "<aside className=\"fixed\">Text</aside>"): string {
  return component(`<><div ${scrim} onClick={onClose} />${panel}</>`);
}

function withClass(className: string, before = ""): string {
  return component(`<div className=${className} onClick={onClose}>${PANEL}</div>`, before);
}

function separately(name: string, codes: readonly string[]) {
  return codes.map((code, index) => ({ name: `${name} (${index + 1})`, code }));
}

function reported(name: string, code: string) {
  return { name, code, errors: ERRORS };
}

ruleTester({ lang: "tsx" }).run("require-dialog-role", rule, {
  valid: [
    ...["inset-0", "fixed", "fixed inset-x-0", "relative inset-0", "md:fixed inset-0", "fixed md:inset-0", "fixed inset-0 opacity-0"]
      .map((className) => ({ name: `a cover with ${className}`, code: withClass(`"${className}"`, "const other = \"fixed inset-0\";") })),
    { name: "a class that is only there sometimes", code: withClass("{cn(\"inset-0\", open && \"fixed\", open ? \"absolute\" : \"fixed\")}") },
    { name: "a part of a class name", code: withClass("{`fixed inset-0${busy}`}", "const other = \"inset-0\";") },
    ...separately("a class from an unknown function or a variable that changes", [withClass("{layer(\"fixed inset-0\")}"), withClass("{layer}", "let layer = \"fixed inset-0\"; layer = \"\";")]),
    ...separately("a clear layer in a card", [withClass("\"absolute inset-0\""), container(`<div className="absolute inset-0" onClick={onClose} />${SHEET}`, "className=\"absolute inset-0\""), component(`<div className="absolute inset-0" onClick={onClose}><div className="bg-white" ${STOP}>Text</div></div>`)]),
    ...["alert", "grid", "log", "progressbar", "status", "toolbar", "tooltip", "tree"].map((role) => ({ name: `a panel with the role ${role}`, code: around(undefined, `<div role="${role}" ${STOP}>Text</div>`) })),
    ...separately("an app frame with a sidebar that needs a scrim on a phone", [container(`{open && ${SCRIM}}<aside>Menu</aside><main>Page</main>`), container(`{open && ${SCRIM}}{busy && <aside>Menu</aside>}`), container(`<div className="absolute inset-0 bg-black/50 lg:hidden" onClick={onClose} /><aside>Menu</aside>`), container(`${SCRIM}<aside className="lg:static">Menu</aside>`)]),
    ...separately("a part of an imported dialog in the panel", [around(undefined, `<div ${STOP}><Dialog.Content>Text</Dialog.Content></div>`), around(undefined, `<div ${STOP}><DialogSurface>Text</DialogSurface></div>`)]),
    { name: "a cover without a class", code: component(`<div onClick={onClose}>${PANEL}</div>`, "const other = \"inset-0\";") },
    { name: "a cover that is another component", code: component(`<div><Overlay className="fixed inset-0" onClick={onClose}>${PANEL}</Overlay><styles.div className="fixed inset-0" onClick={onClose}>${PANEL}</styles.div></div>`) },
    ...["role=\"dialog\"", "role=\"alertdialog\"", "role=\"menu\"", "role=\"listbox\"", "role={role}", "aria-modal=\"true\"", "popover=\"auto\"", "role=\"dialog\" {...rest}"]
      .map((attribute) => ({ name: `content with ${attribute}`, code: around(undefined, `<div ${STOP}><p ${attribute}>Text</p></div>`) })),
    { name: "a role on the cover", code: around("onClick={onClose} role=\"dialog\"") },
    ...separately("a role on the panel, and a native dialog in it", [around(undefined, `<div role="dialog" ${STOP}>Text</div>`), around(undefined, `<div ${STOP}><dialog>Text</dialog></div>`)]),
    { name: "a role around the cover", code: component(`<div role="dialog"><Frame><div className="fixed inset-0" onClick={onClose}>${PANEL}</div></Frame></div>`) },
    { name: "a library dialog around the cover", code: component(`<Dialog.Popup><div className="fixed inset-0" onClick={onClose}>${PANEL}</div></Dialog.Popup>`) },
    { name: "a component that hands its role to the cover", code: component(`<div><Content asChild><div className="fixed inset-0" onClick={onClose}>${PANEL}</div></Content><Popup render={<div className="fixed inset-0" onClick={onClose}>${PANEL}</div>} /><Popup as={<div className="fixed inset-0" onClick={onClose}>${PANEL}</div>} /></div>`) },
    { name: "a component of the file with the role", code: `${around(undefined, `<div ${STOP}><Body /></div>`)} function Body() { return <Inner />; } const Inner = () => <p role="dialog">Text</p>;` },
    { name: "a constant with the role", code: around(undefined, `<div ${STOP}>{body}</div>`, "const body = <p role=\"dialog\">Text</p>;") },
    { name: "a spread on the cover", code: around("onClick={onClose} {...props}") },
    { name: "a spread on the panel", code: around(undefined, `<div ${STOP} {...props}>Text</div>`) },
    ...separately("a panel that is another component", [around(undefined, `<Panel ${STOP}>Text</Panel>`), container(`${SCRIM}<Panel /><p>Hint</p>`), container(`${SCRIM}{children}<p>Hint</p>`)]),
    ...["<img src=\"a.png\" STOP />", "<video STOP><source src=\"a.mp4\" /></video>", "<canvas STOP>Chart</canvas>", "<svg STOP><path /></svg>", "<picture STOP><img src=\"a.png\" /></picture>", "<motion.svg STOP><path /></motion.svg>"]
      .map((picture) => ({ name: `an enlarged ${picture.slice(1, 8)}`, code: around(undefined, picture.replace("STOP", STOP)) })),
    { name: "a panel without children", code: around(undefined, `<div ${STOP} /><div ${STOP}>{" "}{/* empty */}{null}</div>`) },
    { name: "a full-size layer that stops the click", code: around(undefined, `<div className="absolute inset-0" ${STOP}>Text</div>`) },
    { name: "a panel that lets the click through", code: around(undefined, "<div>Text</div><div onClick={track}>Text</div>") },
    { name: "a panel that does more than stop the click, or nothing", code: around(undefined, "<div onClick={(event) => { event.stopPropagation(); open(); }}>Text</div><div onClick={(event) => { event.preventDefault(); }}>Text</div><div onClick={() => {}}>Text</div><div onClick={(event) => event.stopPropagation}>Text</div>") },
    { name: "a comparison of something else", code: around("onClick={(event) => { if (event.target === busy || event.currentTarget === busy || event.target > event.currentTarget) onClose(); }}", "<div>Text</div>") },
    { name: "a cover that opens something", code: around("onClick={() => { go(\"card\"); }}", `<div ${STOP}><button onClick={() => { remove(); }}>Delete</button><a onClick={() => { go("help"); }}>Help</a></div>`) },
    ...["setShown(true)", "setShown()", "setShown(busy)", "setShown(-busy)", "setShown(1)", "settle(false)", "log(false)", "log(!busy)", "onToggleStar()", "toggle()", "closed()"]
      .map((call) => ({ name: `a cover that calls ${call}`, code: around(`onClick={() => { ${call}; }}`) })),
    { name: "a cover that only hovers", code: around("onMouseEnter={onClose}") },
    { name: "handlers that call each other", code: around("onClick={first}", PANEL, "function first() { second(); } function second() { first(); }") },
    { name: "a full view without a closing backdrop", code: container(`<h1>Call</h1><button onClick={onClose}>Close</button>`) },
    { name: "a container that does not cover the page", code: container(SCRIM + SHEET, "className=\"relative\"") },
    ...separately("a scrim that does not close, or does not cover", [container(`<div className="absolute inset-0" />${SHEET}`), container(`<div className="absolute" onClick={onClose} />${SHEET}`)]),
    { name: "a scrim that holds something", code: container(`<div className="absolute inset-0" onClick={onClose}>Text</div>${SHEET}`) },
    ...separately("a scrim after the content, or with nothing over it", [container(SHEET + SCRIM), container(SCRIM), container(`${SCRIM}<i className="absolute" />`)]),
    ...["Overlay", "Button {...props}", "Buttons", "UI.Button"].map((name) => ({ name: `a scrim that is <${name}>`, code: container(`<${name} className="absolute inset-0" onClick={onClose} />${SHEET}`) })),
    ...["{open && SCRIM}SHEET", "{open && SCRIM}{busy && SHEET}", "{open ? SCRIM : null}{open ? null : SHEET}", "{open ? SCRIM : null}{busy ? SHEET : null}"]
      .map((layers) => ({ name: `a part of the page beside a scrim: ${layers}`, code: component(`<>${layers.replace("SCRIM", SCRIM).replace("SHEET", SHEET)}</>`) })),
    { name: "a container with the role", code: container(SCRIM + SHEET, "className=\"fixed inset-0\" role=\"dialog\"") },
    ...separately("a clear click catcher behind a menu", [fragment("className=\"fixed inset-0 z-10\""), fragment("className=\"fixed inset-0 bg-transparent\" style={{ zIndex: 1 }}")]),
    ...["hidden", "static", "sticky", "relative", "invisible"].map((name) => ({ name: `a sidebar that is ${name} at some width`, code: fragment("className=\"fixed inset-0 bg-black/50\"", `<aside className="fixed lg:${name}">Text</aside>`) })),
    ...["sm", "md", "lg", "xl", "2xl", "max-lg"].map((width) => ({ name: `a scrim that is hidden at ${width}`, code: fragment(`className="fixed inset-0 bg-black/50 ${width}:hidden"`) })),
    ...separately("a role in the fragment or around it", [fragment("className=\"fixed inset-0 bg-black/50\"", "<aside role=\"dialog\">Text</aside>"), component(`<div role="dialog"><>${SCRIM}${SHEET}</></div>`)]),
    { name: "a panel beside a scrim in a fragment that is no cover", code: fragment("className=\"absolute bg-black/50\"", "<aside>inset-0</aside>") },
    { name: "a test file", filename: "src/view.test.tsx", code: around() },
  ],
  invalid: [
    reported("a backdrop around a panel", around()),
    { name: "the place of the report", code: "const View = ({ onClose }) => <p>\n<b className=\"fixed inset-0\" onClick={onClose}><i onClick={(e) => e.stopPropagation()}>Text</i></b></p>;", errors: [{ messageId: "missingRole", line: 2, column: 1, endColumn: 48 }] },
    ...["onMouseDown", "onPointerDown"].map((name) => reported(`a backdrop and panel with ${name}`, around(`${name}={onClose}`, `<div ${name}={(event) => { event.stopPropagation(); }}>Text</div>`))),
    ...["className=\"absolute inset-0 bg-black/50\"", "className=\"absolute inset-0\" style={{ background: \"#0008\" }}"].map((look) => reported(`a backdrop in a frame with ${look}`, component(`<div ${look} onClick={onClose}>${PANEL}</div>`))),
    reported("a container in a frame with a tinted scrim", container(SCRIM + SHEET, "className=\"absolute inset-0\"")),
    reported("a notice inside the panel", around(undefined, `<div ${STOP}><p role="alert">Text</p></div>`)),
    reported("a dialog of the file without a role", `${around(undefined, `<div ${STOP}><DialogBody /></div>`)} function DialogBody() { return <p>Text</p>; }`),
    reported("classes from cn and constants", withClass("{cn(layer, busy && \"blur\")}", "const base = \"fixed\"; const layer = cn(base, \"inset-0\");")),
    reported("classes in a template", withClass("{`fixed inset-0 ${busy ? \"z-10\" : \"\"}`}")),
    reported("animated elements", component(`<motion.div className="fixed inset-0" onClick={onClose}><m.div ${STOP}>Text</m.div></motion.div>`)),
    ...["role=\"region\"", "role=\"presentation\"", "role", "aria-hidden=\"true\"", "role=\"menuitem\"", "aria-label=\"dialog\""].map((attribute) => reported(`a backdrop with ${attribute}`, around(`${attribute} onClick={onClose}`))),
    reported("a role beside the cover", component(`<div><p role="dialog">Text</p><div className="fixed inset-0" onClick={onClose}>${PANEL}</div></div>`)),
    reported("a prop that holds the view", component(`<Page actions={<div className="fixed inset-0" onClick={onClose}>${PANEL}</div>} />`)),
    reported("an imported component in the panel", around(undefined, `<div ${STOP}><Body /></div>`)),
    reported("components of the file that use each other", `${around(undefined, `<div ${STOP}><First /></div>`)} function First() { return <Second />; } function Second() { return <First />; }`),
    reported("a spread deeper in the panel", around(undefined, `<div ${STOP}><input {...props} /></div>`)),
    reported("a picture with a caption", around(undefined, `<figure ${STOP}><img src="a.png" /></figure>`)),
    reported("a panel in a condition", around(undefined, `{open && <AnimatePresence>{busy ? null : <>${PANEL}</>}</AnimatePresence>}`)),
    reported("a panel in the other branch", around(undefined, `{busy ? <Spinner /> : ${PANEL}}{busy ? ${PANEL} : <Spinner />}`)),
    reported("a panel that stops the click in a local function", around(undefined, "<div onClick={stop}>Text</div>", "const stop = useCallback((event) => { event.stopPropagation(); }, []);")),
    ...["event.target === event.currentTarget && onClose()", "{ if (event.currentTarget !== event.target) return; onClose(); }"]
      .map((body) => reported(`a handler with ${body}`, around(`onClick={(event) => ${body}}`, "<div>Text</div>"))),
    reported("a local handler that compares the target", around("onClick={leave}", "<div>Text</div>", "function leave(event) { if (event.target == event.currentTarget) onClose(); }")),
    ...["() => { if (!busy) onClose(); }", "props?.onClose", "() => props.onClose?.()", "busy ? undefined : onClose", "busy ? onClose : undefined", "!busy && onClose", "closeAll", "onDismiss", "handleCancel", "hideSheet", "onToggle", "() => onToggle()", "onClose as Handler",
      "() => setShown(false)", "() => setShown(null)", "() => setShown(undefined)", "() => setShown(\"\")", "() => setShown(!shown)", "() => setShown((old) => !old)", "() => onOpenChange(false)", "() => onVisibleChange(false)", "() => toggleOpen(false)", "() => openMenu(false)"]
      .map((handler) => reported(`a cover with ${handler}`, around(`onClick={${handler}}`))),
    reported("a guarded local function", around("onClick={leave}", PANEL, "const leave = () => { if (!busy) finish(); }; const finish = useCallback(() => { setShown(false); }, []);")),
    reported("the same handler as a button in the panel", around("onClick={() => { go(\"people\"); }}", `<div ${STOP}><button onClick={() => { go("people"); }}>Keep</button></div>`)),
    reported("the same handler as another component in the panel", around("onClick={() => { go(\"people\"); }}", `<div ${STOP}><Press onClick={() => { go("people"); }}>Keep</Press></div>`)),
    reported("a scrim beside the panel in a container", container(SCRIM + SHEET)),
    ...["Button", "IconButton"].map((name) => reported(`a shared ${name} as the scrim`, container(`<${name} className="absolute inset-0" onClick={onClose} />${SHEET}`))),
    reported("a clear button as the scrim, and a layer with the colour", container(`<button className="absolute inset-0" onClick={onClose}>{" "}</button><i className="absolute inset-0 bg-black/50" />{open && ${SHEET}}`)),
    reported("a scrim with only a line break in it", container(`<div className="absolute inset-0" onClick={onClose}>\n</div>${SHEET}`)),
    reported("a panel in a full-size layer", container(`${SCRIM}<div className="absolute inset-0">${SHEET}</div>`)),
    reported("a scrim and a panel with the same condition in a container", container(`{open && ${SCRIM}}{open && ${SHEET}}`)),
    reported("a fragment in a container", container(`<>${SCRIM}${SHEET}</>`)),
    ...["className=\"fixed inset-0 bg-black/50\"", "className=\"fixed inset-0 backdrop-blur-sm\"", "className=\"fixed inset-0\" style={{ background: \"#0008\" }}", "className=\"fixed inset-0\" style={{ backdropFilter: \"blur(4px)\" }}"]
      .map((scrim) => reported(`a fragment with a scrim with ${scrim}`, fragment(scrim))),
    ...["{open && SCRIM}{open && SHEET}", "{open ? SCRIM : null}{open ? SHEET : null}", "{open ? null : SCRIM}{open ? null : SHEET}", "<AnimatePresence>{open && SCRIM}</AnimatePresence>{open && SHEET}"]
      .map((layers) => reported(`a fragment with ${layers}`, component(`<>${layers.replace("SCRIM", SCRIM).replace("SHEET", SHEET)}</>`))),
    reported("a fragment that is only there sometimes", component(`<div>{open && <>${SCRIM}${SHEET}</>}</div>`)),
    reported("a fragment in a fragment", component(`<><>${SCRIM}${SHEET}</></>`)),
    reported("a panel with other classes at some width", fragment("className=\"fixed inset-0 bg-black/50\"", "<aside className=\"fixed md:w-80 relative\">Text</aside>")),
    { name: "two backdrops in one file", code: component(`<p>{open && <div className="fixed inset-0" onClick={onClose}>${PANEL}</div>}<>${SCRIM}${SHEET}</></p>`), errors: [...ERRORS, ...ERRORS] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-dialog-role"])).resolves.toBeGreaterThan(0);
});
