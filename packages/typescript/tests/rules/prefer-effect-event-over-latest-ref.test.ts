import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-effect-event-over-latest-ref.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useCallback, useEffect, useInsertionEffect, useLayoutEffect, useRef } from 'react';\n";
const preferred = [{ messageId: "preferEffectEvent" }];

ruleTester({ lang: "tsx" }).run("prefer-effect-event-over-latest-ref", rule, {
  valid: [
    { name: "read in an event handler", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); return <button onClick={() => send(r.current)} />; }` },
    { name: "read in a useCallback", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); const go = useCallback(() => send(r.current), []); return go; }` },
    { name: "ref returned from a hook", code: `${HEAD}function useLatest(v) { const r = useRef(v); useEffect(() => { r.current = v; }); return r; }` },
    { name: "ref written outside the mirror", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { r.current = read(); go(r.current); }, []); }` },
    { name: "ref written by an event handler", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => tick(() => r.current), []); return <i onClick={() => { r.current = 0; }} />; }` },
    { name: "effect does other work", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; log(v); }, [v]); useEffect(() => tick(() => r.current), []); }` },
    { name: "assignment evaluates work at effect time", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = collectSample(v); }, [v]); useEffect(() => tick(() => r.current), []); }` },
    { name: "a nested component reads the ref in its own effect", code: `${HEAD}function Parent({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); function Child() { useEffect(() => tick(() => r.current), []); return null; } return <Child />; }` },
    { name: "a nested component mirrors a ref owned by its parent", code: `${HEAD}function Parent({ v }) { const r = useRef(v); function Child() { useEffect(() => { r.current = v; }, [v]); useEffect(() => tick(() => r.current), []); return null; } return <Child />; }` },
    { name: "concise arrow returns the assigned value", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => (r.current = v), [v]); useEffect(() => tick(() => r.current), []); }` },
    { name: "assignment also returns a React cleanup", code: `${HEAD}function F({ cleanup }) { const r = useRef(cleanup); useEffect(() => (r.current = cleanup), [cleanup]); useEffect(() => tick(() => r.current()), []); }` },
    { name: "the mirror callback has an effect-time default parameter", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect((_sample = collectSample(v)) => { r.current = v; }, [v]); useEffect(() => tick(() => r.current), []); }` },
    { name: "another effect destructures into the ref", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { [r.current] = [0]; send(r.current); }, []); }` },
    { name: "another effect deletes the ref value", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { delete r.current; send(r.current); }, []); }` },
    { name: "another effect uses the ref as a loop target", code: `${HEAD}function F({ v, values }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { for (r.current of values) send(r.current); }, [values]); }` },
    { name: "ref passed as a JSX ref", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); return <div ref={r} />; }` },
    { name: "never read", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); }` },
    { name: "not a useRef", code: `${HEAD}function F({ v }) { const r = makeBox(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); }` },
    { name: "read during render", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); return r.current; }` },
    { name: "an earlier effect compares with the previous value", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { if (r.current !== v) send(v); }, [v]); useEffect(() => { r.current = v; }, [v]); }` },
    { name: "a layout effect compares with the value a passive mirror stored last", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useLayoutEffect(() => { if (r.current !== v) send(v); }, [v]); }` },
    { name: "a flag marks the first run", code: `${HEAD}function F({ v }) { const r = useRef(false); useEffect(() => { r.current = true; }, []); useEffect(() => load(v).then(() => { if (r.current) send(v); }), [v]); }` },
    { name: "test file", filename: "f.test.tsx", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); }` },
  ],
  invalid: [
    { name: "callback mirrored for a subscription", code: `${HEAD}function F({ room, onEnd }) { const r = useRef(onEnd); useEffect(() => { r.current = onEnd; }, [onEnd]); useEffect(() => room.on(() => r.current?.()), [room]); }`, errors: preferred },
    { name: "value read by an animation loop", code: `${HEAD}function F({ value }) { const target = useRef(value); useEffect(() => { target.current = value * 100; }, [value]); useEffect(() => { const tick = () => { draw(target.current); frame = requestAnimationFrame(tick); }; let frame = requestAnimationFrame(tick); return () => cancelAnimationFrame(frame); }, []); }`, errors: preferred },
    { name: "two refs mirrored in one effect", code: `${HEAD}function F({ a, b }) { const ra = useRef(a); const rb = useRef(b); useEffect(() => { ra.current = a; rb.current = b; }); useEffect(() => poll(() => ra.current + rb.current), []); }`, errors: preferred },
    { name: "a later layout effect reads a layout mirror", code: `${HEAD}function F({ step }) { const latest = useRef(step); useLayoutEffect(() => { latest.current = step; }); useLayoutEffect(() => { const on = () => latest.current(1); window.addEventListener('keydown', on); return () => window.removeEventListener('keydown', on); }, []); }`, errors: preferred },
    { name: "a listener attached in a layout effect reads a passive mirror", code: `${HEAD}function F({ step }) { const latest = useRef(step); useEffect(() => { latest.current = step; }); useLayoutEffect(() => { const on = () => latest.current(1); window.addEventListener('keydown', on); return () => window.removeEventListener('keydown', on); }, []); }`, errors: preferred },
    { name: "namespace import", code: "import * as React from 'react';\nfunction F({ v }) { const r = React.useRef(v); React.useEffect(() => { r.current = v; }); React.useEffect(() => tick(() => r.current), []); }", errors: preferred },
    { name: "concise arrow void assignment", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => void (r.current = v), [v]); useEffect(() => tick(() => r.current), []); }`, errors: preferred },
    { name: "computed current access", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r["current"] = v; }, [v]); useEffect(() => tick(() => r["current"]), []); }`, errors: preferred },
    { name: "a declared local callback reads the ref", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { function read() { send(r.current); } tick(read); }, []); }`, errors: preferred },
    { name: "a local callback alias reads the ref", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { const read = () => r.current; const alias = read; send(alias()); }, []); }`, errors: preferred },
    { name: "a callback factory creates the subscribed reader", code: `${HEAD}function F({ v, room }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { function makeHandler(topic) { return () => send(topic, r.current); } const handler = makeHandler("ended"); room.on("ended", handler); return () => room.off("ended", handler); }, [room]); }`, errors: preferred },
    { name: "an unused literal default has no effect-time work", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect((_unused = 0) => { r.current = v; }, [v]); useEffect(() => tick(() => r.current), []); }`, errors: preferred },
    { name: "a direct read after the mirror sees the latest value", code: `${HEAD}function F({ v, k }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { send(r.current); }, [k]); }`, errors: preferred },
    { name: "a direct read in a later phase sees the latest value", code: `${HEAD}function F({ v, k }) { const r = useRef(v); useLayoutEffect(() => { send(r.current); }, [k]); useInsertionEffect(() => { r.current = v; }, [v]); }`, errors: preferred },
    { name: "an earlier effect subscribes a declared callback", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { function read() { send(r.current); } return tick(read); }, []); useEffect(() => { r.current = v; }, [v]); }`, errors: preferred },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-effect-event-over-latest-ref"])).resolves.toBeGreaterThan(0);
});
