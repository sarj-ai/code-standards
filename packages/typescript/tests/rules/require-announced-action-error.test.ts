import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-announced-action-error.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "silentError" }];
const IMPORTS = "import { startTransition, useActionState, useCallback, useEffect, useRef, useState } from \"react\";";
const SHOWN = "{error ? <p>{error}</p> : null}";
const SUBMIT = "const submit = async () => { setError(null); const answer = await save(); if (!answer.ok) setError(answer.reason); };";
const BUTTON = "<button onClick={submit}>Save</button>";

interface View {
  readonly code?: string;
  readonly control?: string;
  readonly after?: string;
}

function view(shown: string, { code = SUBMIT, control = BUTTON, after = "" }: View = {}): string {
  return `${IMPORTS} export function View({ save, rows, busy, text, props }) { const [error, setError] = useState(null); ${code} return <div>${control}${shown}</div>; } ${after}`;
}

function named(name: string, set: string, shown: string): string {
  return `${IMPORTS} export function View({ save, t }) { const [${name}, setIt] = useState(null); const submit = async () => { ${set} }; return <div>${BUTTON}${shown}</div>; }`;
}

function controlled(control: string, code = ""): string {
  return view(SHOWN, { code, control });
}

function separately(name: string, codes: readonly string[]) {
  return codes.map((code, index) => ({ name: `${name} (${index + 1})`, code }));
}

function reported(name: string, codes: readonly string[]) {
  return separately(name, codes).map((test) => ({ ...test, errors: ERRORS }));
}

const NOTE = "{note && <p>{note}</p>}";
const FAILED = "{step.kind === \"failed\" && <p>{step.message}</p>}";

ruleTester({ lang: "tsx" }).run("require-announced-action-error", rule, {
  valid: [
    ...["role=\"alert\"", "role=\"status\"", "role=\"log\"", "role={role}", "aria-live=\"polite\"", "aria-live={live}", "{...props}", "id=\"phone-error\"", "ref={box}", "autoFocus", "aria-hidden=\"true\"", "role=\"dialog\"", "role=\"alertdialog\""]
      .map((attribute) => ({ name: `an element with ${attribute}`, code: view(`{error ? <p ${attribute}>{error}</p> : null}`) })),
    ...separately("a part of the element that announces it", [
      view("{error ? <div><p role=\"alert\">{error}</p></div> : null}"), view("{error ? <output>{error}</output> : null}"), view("{error ? <dialog open>{error}</dialog> : null}"), view("{error ? <div><Alert>{error}</Alert></div> : null}"), ...["Alert", "FieldError", "UI.Message", "Banner", "Toast"].map((name) => view(`{error ? <div><${name} text={error} /><p>Your draft is kept.</p></div> : null}`)),
    ]),
    ...separately("a live region around it", [
      view(`<div aria-live="polite">${SHOWN}</div>`), view(`<output>${SHOWN}</output>`), view(`<div {...props}>${SHOWN}</div>`), view(`<Alert>${SHOWN}</Alert>`), view(`<Snackbar open>${SHOWN}</Snackbar>`), view(`<UI.Notice><div>${SHOWN}</div></UI.Notice>`),
      view(`<Box>${SHOWN}</Box>`, { after: "function Box({ children }) { return <div><p role=\"alert\">{children}</p></div>; }" }),
      view(`<Box>${SHOWN}</Box>`, { after: "const Box = ({ children }) => <output>{children}</output>;" }),
    ]),
    ...separately("another live region with the same state", [
      view(`<p role="alert">{error}</p>${SHOWN}`), view(`<LiveRegion message={error} />${SHOWN}`), view(`<UI.Alert>{error}</UI.Alert>${SHOWN}`),
      view(`<p role="alert">{message}</p>${SHOWN}`, { code: `${SUBMIT} const message = error ? text(error) : null;` }),
      named("step", "setIt({ kind: \"busy\" }); if (!(await save())) setIt({ kind: \"failed\" });", `<p role="status">{step.message}</p>${FAILED}`),
    ]),
    { name: "a hidden element around it", code: view(`<div aria-hidden>${SHOWN}</div>`) },
    ...separately("a component that draws it", [view("{error ? <Notice>{error}</Notice> : null}"), view("{error ? <styles.p>{error}</styles.p> : null}")]),
    ...separately("a control that appears", ["a", "button", "input", "label", "option", "select", "textarea"].map((tag) => view(`{error ? <${tag}>Try again</${tag}> : null}`))),
    ...separately("an element without a text", [view("{error ? <i className={error} /> : null}"), view("{error ? <i>{\" \"}{null} ! </i> : null}")]),
    ...separately("a condition that swaps content", [view("{error ? <p>{error}</p> : <p>Hint</p>}"), view("{error ? <p>{error}</p> : text}")]),
    ...separately("a condition that is not drawn here", [
      view("<div role=\"alert\">{shown}</div>", { code: `${SUBMIT} const shown = error ? <p>{error}</p> : null;` }), view(`<Field hint=${SHOWN} />`), view("<Field hint={busy ? null : error ? <p>{error}</p> : null} />"),
    ]),
    ...separately("a condition that is not the error", [
      view("{!error && <p>Saved</p>}"), view("{error ? null : <p>Saved</p>}"), view("{error === null && <p>Saved</p>}"), view("{error !== null ? null : <p>Saved</p>}"), view("{busy && <p>Saving</p>}"),
      view("{(error || busy) && <p>Wait</p>}"), view("{!(error && busy) && <p>Saved</p>}"), view("{error !== \"late\" && <p>Saved</p>}"), view("{error > 1 && <p>Many</p>}"), view("{error <= 0 && <p>None</p>}"), view("{(() => error) && <p>Text</p>}"),
      view("{line && <p>Saved</p>}", { code: `${SUBMIT} const line = error ? "Failed" : "Saved";` }), view("{error || <p>Saved</p>}"), view("{error ?? <p>Saved</p>}"),
    ]),
    { name: "one alert for each row", code: view("{rows.map((row) => error && <p>{row}</p>)}") },
    ...separately("an error that an effect, the render or a hook also sets", [
      view(SHOWN, { code: `${SUBMIT} useEffect(() => { load().catch(() => { setError("No"); }); }, []);` }),
      view(SHOWN, { code: `${SUBMIT} useEffect(() => { submit(); }, [submit]);` }),
      view(SHOWN, { code: `${SUBMIT} if (busy) setError("No");` }),
      view(SHOWN, { code: `${SUBMIT} useMutation({ onError: () => { setError("No"); } });` }),
      view(SHOWN, { code: `${SUBMIT} useShortcut("s", submit);` }),
      view(SHOWN, { code: `${SUBMIT} latest.current = submit;` }),
      view(SHOWN, { code: `${SUBMIT} const api = { submit }; register(api.submit);` }),
      view(SHOWN, { control: `${BUTTON}<Form setError={setError} />` }),
      view(SHOWN, { control: `${BUTTON}{text(() => submit)}` }),
      `${IMPORTS} const View = ({ save, busy }) => { const [error, setError] = useState(null); ${SUBMIT} if (busy) setError(save()); return <div>${BUTTON}${SHOWN}</div>; };`,
    ]),
    { name: "an error that nothing sets", code: view(SHOWN, { code: "function unused() { if (busy) setError(\"No\"); }", control: "" }) },
    ...separately("an error that only a component or the page sets", ["onLoad", "onError", "onDisconnected", "onTimeUpdate", "onEnded", "onMouseEnter", "onFocus", "onOpenChange", "onReady", "validate", "transaction"].map((name) => controlled(`<Player ${name}={() => { setError(save()); }} />`))),
    ...separately("a check while the user types", [
      controlled("<textarea onChange={(event) => { setError(check(event)); }} />"), controlled("<input type=\"text\" onInput={(event) => { setError(check(event)); }} />"), controlled("<Field onValueChange={(value) => { setError(check(value)); }} />"), controlled(`${BUTTON}<Field onTextChange={(value) => { setError(check(value)); }} />`, SUBMIT),
      `${IMPORTS} function View({ save }) { const [form, setForm] = useState({}); return <div><button onClick={async () => { setForm(await save()); }} /><input onChange={() => { setForm({ error: "Invalid" }); }} />{form.error && <p>{form.error}</p>}</div>; }`,
    ]),
    ...separately("a choice and no outcome", [
      `${IMPORTS} function View() { const [tab, setTab] = useState("calls"); return <div><button onClick={() => setTab("errors")} /><button onClick={() => { setTab("calls"); }} />{tab === "errors" && <p>Calls with errors</p>}</div>; }`,
      `${IMPORTS} function View({ kinds }) { const [problem, setProblem] = useState(null); const pick = (kind) => { setProblem(kind); }; return <div>{kinds.map((kind) => <button onClick={() => { pick(kind); }} />)}{problem && <p>{problem}</p>}</div>; }`,
      controlled("<Table onRowClick={pick} />", "const pick = useCallback((row) => { setError(row); }, []);"), controlled("<Table onRowClick={pick} />", "const pick = (row) => { setError(error === row ? null : row); };"), controlled("<Table onRowClick={pick} />", "const pick = (row) => { setError((old) => old === row ? null : row); };"),
      controlled("<Table onRowClick={pick} />", "const pick = async (row) => { setError(row); await save(row); };"), controlled("<Table onRowClick={pick} />", "const pick = (row) => { if (row !== error) setError(row); else setError(null); };"),
      controlled("<Table onRowClick={pick} />", "const pick = (row) => { startTransition(() => { setError(row); }); };"), controlled("<button onClick={() => { setError(!error); }} />"), controlled("{rows.map((row) => <i onKeyDown={(event) => { if (event.key) setError(row); }} />)}"), controlled("<button onClick={() => { setError(true); }} />"), controlled("<Table onRowClick={(row) => { setError(row.reason); }} />"),
      `${IMPORTS} function View({ router }) { const [tab, setTab] = useState("all"); const pick = async (next) => { setTab(next); await router.push(next); }; return <div><button onClick={() => pick("failed")} />{tab === "failed" && <p>Calls that failed</p>}</div>; }`,
    ]),
    ...separately("a text that is no error", [
      named("note", "setIt(await save());", NOTE), named("note", "const saved = await save(); setIt(saved ? \"Saved\" : \"Could not save\");", NOTE), named("note", "setIt({ data: await save(), error: null });", "{note && <p>{note.data}</p>}"),
      named("note", "try { await save(); setIt(\"Saved\"); } catch { setIt(\"Could not save\"); }", NOTE), named("step", "setIt({ kind: await save() });", "{step.kind === \"done\" && <p>Saved</p>}"), named("step", "setIt({ kind: await save() });", "{step.message && <p>{step.message}</p>}"),
      named("note", "save().then(setIt);", NOTE).replaceAll("setIt", "setErrorNote"), named("note", "setIt(await api.listFailedCalls());", NOTE), named("note", "setIt(await fetchRequiredDocuments?.(t));", NOTE), named("problem", "setIt(await save());", "{problem && <h2>{problem.text}</h2>}"), named("step", "await save(); setIt(\"problem\");", "{step === \"problem\" && <p>Describe it</p>}"), named("terror", "setIt(await save());", "{terror && <p>{terror}</p>}"),
    ]),
    ...separately("a function that says it in another way", [
      ..."toast(text) toast.error(text) sonner.toast(text) showToast(text) pushToast(text) addToast(text) notifyUser(text) announce(text) box.current?.focus() form.setFocus(text) focusFirstInvalid(box) enqueueSnackbar(text) message.error(text) notifications.show(text) notification.error(text) toaster.create(text) setAnnouncement(text) box.reportValidity() box.current.showModal() showErrorToast(text) toastError(text) errorToast(text) messageApi.error(text) alert(text) window.alert(text)".split(") ").map((call) => `${call.replace(/\)?$/u, ")")};`),
    ].map((call) => view(SHOWN, { code: SUBMIT.replace("if (", `${call} if (`) }))),
    { name: "a toast around the function that sets the state", code: view(SHOWN, { code: "const submit = () => { save().catch(() => { setError(\"No\"); }); toast(\"No\"); };" }) },
    { name: "an effect that moves the focus to the error", code: view(SHOWN, { code: `${SUBMIT} useEffect(() => { if (error) box.current.focus(); }, [error]);` }) },
    ...separately("a state that this file does not show", [
      "export function View({ error }) { return <div>{error ? <p>{error}</p> : null}</div>; }", view(SHOWN).replace("from \"react\"", "from \"./state\""), view(SHOWN).replace("const [error, setError] = useState(null);", "const { error, setError } = useState(null);"),
      view(SHOWN).replace("const [error, setError] = useState(null);", "const [error] = useState(null);"), view(SHOWN).replace("const [error, setError] = useState(null);", "const [setError, error] = useReducer(useState);"),
    ]),
    { name: "a plain result of an action", code: `${IMPORTS} function View({ add }) { const [state, run] = useActionState(add, null); return <form action={run}>{state && <p>{state.message}</p>}</form>; }` },
    { name: "a condition outside a component", code: `${IMPORTS} const text = <p>{failed && <b>Failed</b>}</p>;` },
    { name: "a test file", filename: "src/view.test.tsx", code: view(SHOWN) },
  ],
  invalid: [
    { name: "the place of the report", code: view("\n{error ? <p className=\"red\">{error}</p> : null}"), errors: [{ messageId: "silentError", line: 2, column: 10, endColumn: 29 }] },
    ...["role=\"note\"", "role", "aria-live=\"off\"", "aria-hidden=\"false\"", "className={error}"].map((attribute) => ({ name: `an element with ${attribute}`, code: view(`{error ? <p ${attribute}>{error}</p> : null}`), errors: ERRORS })),
    ...reported("conditions on the error", [
      view("{error && <p>{error}</p>}"), view("{error !== null && <p>{error}</p>}"), view("{error != undefined && <p>{error}</p>}"), view("{error === null ? null : <p>{error}</p>}"), view("{!error ? null : <p>{error}</p>}"), view("{!!error && <p>{error}</p>}"), view("{error === \"late\" && <p>Too late</p>}"),
      view("{error && !busy && <p>{error}</p>}"), view("{!busy && error ? <p>{error}</p> : \"\"}"), view("{!(busy || !error) && <p>{error}</p>}"), view("{(error || error) && <p>{error}</p>}"), view("{busy ? <p>Saving</p> : error ? <p>{error}</p> : undefined}"), view("{error ? <p>{error}</p> : false}"),
      view("{error?.message && <p>{error.message}</p>}"), view("{error.code !== \"\" && <p>{error.code}</p>}"), view("{Boolean(error) && <p>{error}</p>}"), view("{(error as string) && <p>{error}</p>}"),
      view("<>{error && (<p>{error}</p>)}</>"), view("<Page footer={<div>{error && <p>{error}</p>}</div>} />"),
    ]),
    ...reported("constants made from the error", ["error ? text(error) : null", "error === null ? null : text(error)", "error && text", "text(busy, error)", "text(error) ?? error", "error"]
      .map((value) => view("{message && <p>{message}</p>}", { code: `${SUBMIT} const message = ${value};` }))),
    ...reported("other elements", [view("{error && <motion.div>{error}</motion.div>}"), view("{error && <m.p>{error}</m.p>}"), view("{error && <div><Icon size={4} /> {error}</div>}"), view("{error && <div><AlertCircle size={4} /> {error}</div>}"), view("{error && <p>Could not save.</p>}"), view("{error && <p>{text(\"failed\")}</p>}")]),
    ...reported("something around it that announces nothing", [
      view(`<Card><section>${SHOWN}</section></Card>`), view(`<Box>${SHOWN}</Box>`, { after: "function Box({ children }) { return <div>{children}</div>; }" }), view(`<p role="alert">{text}</p><p role="status">{busy && "Saving"}</p>${SHOWN}`), view(`<p>{error}</p>${SHOWN}`), view(`<Alert>{text}</Alert><Chart value={error} />${SHOWN}`),
    ]),
    ...reported("actions that set it", [
      ...["onClick", "onSubmit", "onKeyDown", "onPointerDown", "onBlur", "onDrop", "action", "formAction", "onConfirm", "onScenarioChange"].map((name) => controlled(`<Form ${name}={submit} />`, SUBMIT)),
      controlled("<input type=\"file\" onChange={(event) => { setError(check(event)); }} />"), controlled("<input type=\"checkbox\" onChange={(event) => { setError(check(event)); }} />"), controlled("<input type=\"radio\" onChange={(event) => { setError(check(event)); }} />"), controlled("<select onChange={(event) => { setError(check(event)); }} />"),
      controlled(`${BUTTON}<input onChange={() => { setError(null); setError(""); setError(undefined); setError(); setError(busy ? null : false); }} />`, SUBMIT),
    ]),
    ...reported("ways from the action to the error", [
      controlled("<button onClick={() => { save().then(setError); }} />"), controlled("<button onClick={() => { save().then((answer) => { setError(answer); }); }} />"), controlled("<button onClick={() => { startTransition(async () => { setError(await save()); }); }} />"),
      controlled("<form onSubmit={form.handleSubmit(submit)} />", SUBMIT), controlled("<button onClick={busy ? undefined : submit} />", SUBMIT), controlled("<button onClick={!busy && submit} />", SUBMIT), controlled("<button onClick={() => { void (async () => { setError(await save()); })(); }} />"),
      controlled(BUTTON, "async function submit() { await run(); } const run = useCallback(async () => { setError(await save()); }, [save, setError]);"), controlled(BUTTON, "const submit = () => { stream({ onError: (reason) => { setError(reason); } }); };"), controlled(BUTTON, "const submit = () => { setTimeout(() => { setError(\"Too late\"); }, 9); };"),
      controlled(BUTTON, "async function submit(count) { const answer = await save(); if (!answer && count) await submit(count - 1); setError(answer); }"), controlled(BUTTON, "const submit = () => { if (busy) setError(\"Busy\"); };"), controlled(BUTTON, "const submit = () => { try { save(); } catch { setError(\"No\"); } };"),
      controlled(BUTTON, "const submit = () => { setError(check(text)); };"),
      controlled(BUTTON, "const fail = (reason) => { setError(reason); }; const submit = async () => { try { await save(); } catch { fail(\"No\"); } };"), controlled(BUTTON, "function fail(reason) { setError(reason); } const submit = () => { save().catch(() => { fail(\"No\"); }); };"),
      controlled(BUTTON, "const fail = useCallback((reason) => { setError(reason); }, []); const submit = async () => { fail(await save()); };"), controlled(BUTTON, "const submit = () => { const found = check(text); setError(found); };"),
      controlled(BUTTON, "const submit = () => { if (text) return save(text); setError(\"Enter a number\"); };"), controlled(BUTTON, "const submit = () => { setError(!text); };"), controlled("<Drop onReject={() => { setError(\"Too large\"); }} />"), view(SHOWN, { code: `${SUBMIT} useEffect(() => { setError(null); ref.current.focus(); }, []);` }),
    ]),
    ...reported("names of the state", ["phoneErr", "submitErrorText", "failed", "errors", "saveFailure"].map((name) => named(name, "setIt(await save());", `{${name} && <p>Text</p>}`))),
    ...reported("errors in a state with another name", [
      named("note", "try { await save(); } catch { setIt({ text: \"No\" }); }", "{note && <p>{note.text}</p>}"), named("note", "save().catch(() => { setIt(\"No\"); });", NOTE), named("note", "save({ onError: () => { setIt(\"No\"); } });", NOTE),
      ...["\"Could not save\"", "\"Couldn't save\"", "answer.error", "t(\"saveFailed\")", "answer.ok ? null : \"Invalid number\"", "`Unable to save ${answer}`"].map((value) => named("note", `const answer = await save(); setIt(${value});`, NOTE)),
      named("step", "setIt({ kind: \"busy\" }); setIt({ kind: (await save()) ? \"done\" : \"failed\" });", FAILED), named("step", "setIt(await save());", "{step.error && <p>{step.error}</p>}"), named("step", "setIt(await save());", "{step === Step.Error && <p>No</p>}"), named("step", "setIt(await save());", "{step?.fileError ? <p>{step.fileError}</p> : null}"),
      `${IMPORTS} function View({ save }) { const [step, setStep] = useState("idle"); return <div><button onClick={async () => { setStep(await save()); }} /><input onChange={() => { setStep("idle"); }} />{step === "failed" && <p>No</p>}</div>; }`,
    ]),
    ...reported("the state of a form action", [
      `${IMPORTS} function View({ add }) { const [state, run] = useActionState(add, {}); return <form action={run}>{state.status === "error" && state.message ? <p>{state.message}</p> : null}</form>; }`,
      `${IMPORTS} function View({ add }) { const [error, run] = useActionState(add, null); return <form action={run}>{error && <p>{error}</p>}</form>; }`,
    ]),
    { name: "two errors", code: view(`${SHOWN}{error && <b>{error}</b>}`), errors: [...ERRORS, ...ERRORS] },
    { name: "a component that is not exported or named", code: `${IMPORTS} export default memo(({ save }) => { const [error, setError] = useState(null); ${SUBMIT} return <div>${BUTTON}${SHOWN}</div>; });`, errors: ERRORS },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-announced-action-error"])).resolves.toBe(2);
});
