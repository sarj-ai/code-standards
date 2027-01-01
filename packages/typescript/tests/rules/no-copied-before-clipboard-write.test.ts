import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-copied-before-clipboard-write.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "copiedTooEarly" }];
const WRITE = "navigator.clipboard.writeText(value)";
const WRAPPER = "async function copyText(text) { await navigator.clipboard.writeText(text); }";

function button(body: string, { after = "", props = "value, t, save" } = {}): string {
  return `import { useState } from "react"; import { toast } from "sonner";
    export function CopyButton({ ${props} }) { const [copied, setCopied] = useState(null); const copy = async () => { ${body} }; return <button onClick={copy}>{copied}</button>; } ${after}`;
}

function reported(name: string, bodies: readonly string[], after = "") {
  return bodies.map((body, index) => ({ name: `${name} (${index + 1})`, code: button(body, { after }), errors: ERRORS }));
}

function silent(name: string, bodies: readonly string[], after = "") {
  return bodies.map((body, index) => ({ name: `${name} (${index + 1})`, code: button(body, { after }) }));
}

ruleTester({ lang: "tsx" }).run("no-copied-before-clipboard-write", rule, {
  valid: [
    ...silent("waits for the write", [
      `try { await ${WRITE}; setCopied(true); } catch { toast.error("Could not copy"); }`,
      `await ${WRITE}; setCopied(true);`,
      `void ${WRITE}.then(() => { setCopied(true); });`,
      `${WRITE}.then(() => { setCopied(true); }, () => { setCopied(false); });`,
      `toast.promise(${WRITE}, { success: "Copied", error: "Could not copy" });`,
    ]),
    ...silent("takes the success back", [
      `${WRITE}.catch(() => { setCopied(false); }); setCopied(true);`,
      `${WRITE}.catch(showError); setCopied(true);`,
      `let failed = false; await ${WRITE}.catch(() => { failed = true; }); setCopied(!failed);`,
      `let misses = 0; await ${WRITE}.catch(() => { misses++; }); setCopied(misses === 0);`,
    ]),
    ...silent("doesn't say that it was copied", [
      `${WRITE};`,
      `setCopied(null); setCopied(false); setCopied(""); setCopied(undefined); ${WRITE};`,
      `setCopiedState("idle"); setCopied(Status.IDLE); setCopiedById((prev) => ({ ...prev, [id]: false })); ${WRITE};`,
      `setState({ copied: false }); ${WRITE};`,
      `setState((prev) => ({ ...prev, loading: true, copied: false })); ${WRITE};`,
      `setCopying(true); setStatus("copying"); ${WRITE};`,
      `${WRITE}; toast.error("Nothing was copied"); toast.info("If it is not copied, press Ctrl+C");`,
      `${WRITE}; toast.loading("Copied soon"); track("copied");`,
      `${WRITE}; toast.remove("copied-loading"); message.classList.remove("copied");`,
      `${WRITE}; worker.postMessage("done");`,
      `${WRITE}; toast.info("إذا ما تم النسخ اضغط Ctrl+C"); pushToast({ tone: "warning", title: "Verify copied text" });`,
      `${WRITE}; notify("نسخ");`,
    ]),
    ...silent("timers are not setters", [
      `try { await ${WRITE}; } catch { toast.error("Could not copy"); } finally { setTimeout(() => { setCopied(null); }, 1500); }`,
      `${WRITE}; setTimeout(() => setCopied(false), 1500);`,
      `${WRITE}; setTimeout(() => setDone(false), 1500);`,
    ]),
    ...silent("the success may be about other work", [
      `const link = await save(); ${WRITE}.catch(() => undefined); setDone(true); toast.success("Invite created");`,
      `save(value); ${WRITE}; setSaved(true);`,
      `if (value) { ${WRITE}; setDone(true); }`,
      `const id = saveDraft(draft); navigator.clipboard.writeText(id).catch(() => {}); setSaved(true);`,
      `localStorage.setItem("draft", draft.body); navigator.clipboard.writeText(draft.id).catch(() => {}); toast.success("Saved");`,
      `const link = await save(); try { await navigator.clipboard.writeText(link); } catch {} finally { setBusy(false); } toast.success("Invite created");`,
      `await saveDraft(draft); try { await navigator.clipboard.writeText(draft.link); } finally { toast.success("Draft saved"); }`,
      `const link = await saveDraft(draft); void navigator.clipboard.writeText(link).catch(() => undefined).then(() => { setSaved(true); });`,
    ]),
    ...silent("finally with non-copied or handled catch", [
      `try { await ${WRITE}; } catch (err) { console.warn(err); } finally { setDone(true); }`,
      `try { await ${WRITE}; } catch (err) { console.warn(err); } finally { setState({ copied: false }); }`,
      `try { await ${WRITE}; } catch { toast.error("Could not copy"); } finally { showToast(t(toastKey)); }`,
      `await ${WRITE}.finally(() => { setBusy(false); }); setCopied(true);`,
      `try { await ${WRITE}; } finally { setToast({ open: false }); }`,
      `try { await ${WRITE}; } finally { setMessage("idle"); }`,
      `try { await ${WRITE}; } finally { setNotification((prev) => ({ ...prev, pending: false })); }`,
      `try { await ${WRITE}; } finally { setToastState(Status.IDLE); }`,
      `try { await ${WRITE}; } finally { window.parent.postMessage({ type: "clipboard-settled" }, origin); }`,
      `try { await ${WRITE}; } finally { chrome.runtime.sendMessage({ type: "copy-attempt-finished" }); }`,
      `try { await ${WRITE}; } finally { toast.update(loadingToastId, { isLoading: false }); }`,
      `let ok = true; try { await ${WRITE}; } catch { ok = false; } finally { setCopied(ok); }`,
      `try { await ${WRITE}; } catch { legacyCopy(value); } finally { setCopied(true); }`,
      `let ok = true; void ${WRITE}.catch(() => { ok = false; }).finally(() => { setCopied(ok); });`,
      `void ${WRITE}.catch(() => { legacyCopy(value); }).finally(() => { setCopied(true); });`,
    ]),
    ...silent("another path", [`if (!value) { setCopied(true); return; } ${WRITE};`]),
    ...silent("the refusal is handled", [
      `await ${WRITE}.catch(() => { legacyCopy(value); }); setCopied(true);`,
      `try { await ${WRITE}; } catch { return; } setCopied(true);`,
      `try { await ${WRITE}; } catch { setCopied("failed"); return; } setCopied(true);`,
      `try { await ${WRITE}; } catch { legacyCopy(value); } setCopied(true);`,
      `for (const item of items) { try { await ${WRITE}; } catch { break; } setCopied(value); }`,
      `${WRITE}.then(() => true).catch(() => false).then((ok) => { setCopied(ok); });`,
      `${WRITE}.catch(() => false).then((ok) => { setCopied(ok); });`,
      `fireAndForget(${WRITE}, () => { setCopied(false); }); setCopied(true);`,
    ]),
    ...silent("the wrapper gives the result", [
      "copyText(value).then((ok) => { if (ok) setCopied(true); });",
      "copyText(value); setCopied(true);",
    ], "async function copyText(text) { try { await navigator.clipboard.writeText(text); return true; } catch { return false; } }"),
    { name: "navigator is a prop", code: button(`${WRITE}; setCopied(true);`, { props: "navigator, value" }) },
    { name: "navigator is an import", code: `import { navigator } from "./board"; ${button(`${WRITE}; setCopied(true);`)}` },
    { name: "a test", code: button(`${WRITE}; setCopied(true);`), filename: "src/copy-button.test.tsx" },
  ],
  invalid: [
    { name: "floating write followed by setCopied", code: button(`${WRITE}; setCopied(true);`), errors: ERRORS },
    ...reported("a write nobody waits for", [
      `void ${WRITE}; setCopied(value);`,
      `window.navigator.clipboard.write([item]); setState("copied");`,
      `navigator.clipboard?.writeText(value).catch(() => undefined); pushToast({ labelEn: t("en", "ui.copied") });`,
      `${WRITE}.catch((error) => { console.warn(error); }); toast(t("copied"));`,
      `${WRITE}.catch(console.error); notify("تم النسخ");`,
      `${WRITE}; notify("نُسخ المرجع");`,
      `${WRITE}; store.setCopied(true);`,
      `${WRITE}; setState({ copied: true, error: null });`,
      `${WRITE}; setState({ "copied": true });`,
      `${WRITE}; setCopied({ status: true });`,
      `${WRITE}; setCopied({ id: item.id });`,
      `${WRITE}; setCopiedById((prev) => ({ ...prev, [id]: true }));`,
      `${WRITE}; setCopiedById({ ...copiedById, [id]: true });`,
      `${WRITE}; setState({ status: "copied", loading: false });`,
      `${WRITE}.catch(() => { toast.error("Could not copy"); }); setCopied(true);`,
      `setCopied(true); ${WRITE};`,
      `save(value); ${WRITE}; toast.success("Link copied");`,
      `if (value) { ${WRITE}; setCopied(true); }`,
      `switch (action) { case "copy": ${WRITE}; setCopied(true); break; }`,
      `try { void ${WRITE}; } catch (error) { console.warn(error); } toast.success(t("st.copied"));`,
      `try { ${WRITE}; } finally { setCopied(true); }`,
      `try { ${WRITE}; } catch { legacyCopy(value); } finally { setCopied(true); }`,
    ]),
    ...reported("success of the copy alone", [
      `const text = value.trim(); ${WRITE}; setSent("success"); setTimeout(() => { setSent("idle"); }, 3000);`,
      `const text = Object.entries(note).map(([k, v]) => \`\${k}: \${v}\`).join("\\n"); ${WRITE}; setEmrState("success");`,
      `${WRITE}; setDone(true);`,
    ]),
    ...reported("a wrapper in this file", [
      `fireAndForget(copyText(value), "copy"); toast(t("copied"));`,
      "toast.success(\"Copied\"); void copyText(value);",
    ], WRAPPER),
    ...reported("a return-statement wrapper in this file", [
      "copyReturned(value); setCopied(true);",
    ], "function copyReturned(text) { return navigator.clipboard.writeText(text); }"),
    ...reported("a swallowed refusal or finally", [
      `await ${WRITE}.catch(() => {}); setCopied(true);`,
      `await ${WRITE}.catch((err) => { console.warn(err); return; }); setCopied(true);`,
      `void ${WRITE}.catch(() => undefined).then(() => { setCopied(true); });`,
      `void ${WRITE}.catch(() => { toast.error(t("copyFailed")); return; }).then(() => { setCopied(true); });`,
      `void ${WRITE}.catch(() => { return false; }).finally(() => { setCopied(true); });`,
      `void ${WRITE}.finally(() => { setCopied(true); }).catch(() => {});`,
      `void ${WRITE}.finally(() => { showToast(t(toastKey)); });`,
      `void ${WRITE}.finally(() => { showToast(t(toastKey)); }).catch((err) => { console.warn(err); });`,
      `${WRITE}.finally(() => { setBusy(false); }); setCopied(true);`,
      `await ${WRITE}.catch(() => {}).finally(() => { setBusy(false); }); setCopied(true);`,
      `void ${WRITE}.finally(() => { setBusy(false); }).catch(() => {}); setCopied(true);`,
      `return ${WRITE}.finally(() => setCopied(true));`,
      `return ${WRITE}.catch(() => {}).then(() => { setCopied(true); });`,
      `try { await ${WRITE}; } catch { console.warn("copy failed"); } setCopied(true);`,
      `try { await ${WRITE}; } catch (err) { console.warn("copy failed:", String(err)); } setCopied(true);`,
      `try { await ${WRITE}; } catch { toast.error(t("errors.copyFailed")); } setCopied(true);`,
      `try { const clean = value.replaceAll(/\\s+/g, ""); await navigator.clipboard.writeText(clean); } catch {} setCopied(true);`,
      `try { const text = buildShareText(item); await navigator.clipboard.writeText(text); } catch (err) { console.warn(err); } setCopied(true);`,
      `try { const text = buildShareText(item); await navigator.clipboard.writeText(text); } finally { setCopied(true); }`,
      `void ${WRITE}.finally(() => { setCopied(true); });`,
      `void ${WRITE}.catch(() => {}).finally(() => { showToast(t(toastKey)); });`,
      `try { await ${WRITE}; } finally { setCopied(true); }`,
      `try { await ${WRITE}; } finally { showToast(t(toastKey)); }`,
      `try { await ${WRITE}; } catch { console.warn("copy failed"); } finally { showToast(t(toastKey)); }`,
    ]),
    {
      name: "expression-bodied arrow with finally",
      code: `export function CopyButton({ value, setCopied }) { return <button onClick={() => ${WRITE}.finally(() => setCopied(true))}>Copy</button>; }`,
      errors: ERRORS,
    },
    {
      name: "expression-bodied arrow with void catch then",
      code: `export function CopyButton({ value, setCopied }) { return <button onClick={() => void ${WRITE}.catch(() => {}).then(() => setCopied(true))}>Copy</button>; }`,
      errors: ERRORS,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-copied-before-clipboard-write"])).resolves.toBe(2);
});
