import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-effect-event-over-latest-ref.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useCallback, useEffect, useLayoutEffect, useRef } from 'react';\n";
const preferred = [{ messageId: "preferEffectEvent" }];

ruleTester({ lang: "tsx" }).run("prefer-effect-event-over-latest-ref", rule, {
  valid: [
    { name: "read in an event handler", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); return <button onClick={() => send(r.current)} />; }` },
    { name: "read in a useCallback", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); const go = useCallback(() => send(r.current), []); return go; }` },
    { name: "ref returned from a hook", code: `${HEAD}function useLatest(v) { const r = useRef(v); useEffect(() => { r.current = v; }); return r; }` },
    { name: "ref written outside the mirror", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => { r.current = read(); go(r.current); }, []); }` },
    { name: "ref written by an event handler", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }, [v]); useEffect(() => tick(() => r.current), []); return <i onClick={() => { r.current = 0; }} />; }` },
    { name: "effect does other work", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; log(v); }, [v]); useEffect(() => tick(() => r.current), []); }` },
    { name: "ref passed as a JSX ref", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); return <div ref={r} />; }` },
    { name: "never read", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); }` },
    { name: "not a useRef", code: `${HEAD}function F({ v }) { const r = makeBox(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); }` },
    { name: "read during render", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); return r.current; }` },
    { name: "test file", filename: "f.test.tsx", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r.current = v; }); useEffect(() => tick(() => r.current), []); }` },
  ],
  invalid: [
    { name: "callback mirrored for a subscription", code: `${HEAD}function F({ room, onEnd }) { const r = useRef(onEnd); useEffect(() => { r.current = onEnd; }, [onEnd]); useEffect(() => room.on(() => r.current?.()), [room]); }`, errors: preferred },
    { name: "value read by an animation loop", code: `${HEAD}function F({ value }) { const target = useRef(value); useEffect(() => { target.current = value * 100; }, [value]); useEffect(() => { const tick = () => { draw(target.current); frame = requestAnimationFrame(tick); }; let frame = requestAnimationFrame(tick); return () => cancelAnimationFrame(frame); }, []); }`, errors: preferred },
    { name: "two refs mirrored in one effect", code: `${HEAD}function F({ a, b }) { const ra = useRef(a); const rb = useRef(b); useEffect(() => { ra.current = a; rb.current = b; }); useEffect(() => poll(() => ra.current + rb.current), []); }`, errors: preferred },
    { name: "layout effect reads it", code: `${HEAD}function F({ step }) { const latest = useRef(step); useEffect(() => { latest.current = step; }); useLayoutEffect(() => { const on = () => latest.current(1); window.addEventListener('keydown', on); return () => window.removeEventListener('keydown', on); }, []); }`, errors: preferred },
    { name: "namespace import", code: "import * as React from 'react';\nfunction F({ v }) { const r = React.useRef(v); React.useEffect(() => { r.current = v; }); React.useEffect(() => tick(() => r.current), []); }", errors: preferred },
    { name: "concise arrow void assignment", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => void (r.current = v), [v]); useEffect(() => tick(() => r.current), []); }`, errors: preferred },
    { name: "concise arrow direct assignment", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => (r.current = v), [v]); useEffect(() => tick(() => r.current), []); }`, errors: preferred },
    { name: "computed current access", code: `${HEAD}function F({ v }) { const r = useRef(v); useEffect(() => { r["current"] = v; }, [v]); useEffect(() => tick(() => r["current"]), []); }`, errors: preferred },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-effect-event-over-latest-ref"])).resolves.toBeGreaterThan(0);
});
