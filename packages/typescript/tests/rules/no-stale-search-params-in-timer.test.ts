import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-stale-search-params-in-timer.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useSearchParams, useRouter } from 'next/navigation';\nimport { useEffect } from 'react';\nimport { debounce } from './debounce';\n";
const stale = [{ messageId: "noStaleSearchParamsInTimer" }];

ruleTester().run("no-stale-search-params-in-timer", rule, {
  valid: [
    { name: "live location read", code: `${HEAD}function F() { const sp = useSearchParams(); const r = useRouter(); const go = () => setTimeout(() => { const next = new URLSearchParams(window.location.search); r.replace('?' + next); }, 300); return sp.get('q'); }` },
    { name: "binding read outside the timer", code: `${HEAD}function F() { const sp = useSearchParams(); const q = sp.get('q'); setTimeout(() => save(q), 300); }` },
    { name: "timer without the binding", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout(() => save('x'), 300); return sp.toString(); }` },
    { name: "hook from another module", code: "import { useSearchParams } from './local';\nfunction F() { const sp = useSearchParams(); setTimeout(() => save(sp.get('q')), 300); }" },
    { name: "effect re-arms when params change", code: `${HEAD}function F() { const sp = useSearchParams(); useEffect(() => { const id = setTimeout(() => save(sp.get('q')), 300); return () => clearTimeout(id); }, [sp]); }` },
    { name: "dependency derived from the binding", code: `${HEAD}function F() { const sp = useSearchParams(); useEffect(() => { const id = setTimeout(() => save(sp.get('q')), 300); return () => clearTimeout(id); }, [sp.toString()]); }` },
    { name: "useDebouncedCallback calls the latest callback", code: "import { useSearchParams } from 'next/navigation';\nimport { useDebouncedCallback } from 'use-debounce';\nfunction F() { const sp = useSearchParams(); const apply = useDebouncedCallback(() => save(sp.get('q')), 300); }" },
    { name: "effect dependency derived from the binding", code: `${HEAD}function F() { const sp = useSearchParams(); const q = sp.get('q'); useEffect(() => { const id = setTimeout(() => save(sp.get('a')), 300); return () => clearTimeout(id); }, [q]); }` },
    { name: "useMemo debounce re-created with the binding", code: "import { useSearchParams } from 'next/navigation';\nimport { useMemo } from 'react';\nimport { debounce } from './debounce';\nfunction F() { const sp = useSearchParams(); const apply = useMemo(() => debounce(() => save(sp.get('q')), 300), [sp]); }" },
    { name: "shadowed setTimeout", code: `${HEAD}function F(setTimeout) { const sp = useSearchParams(); setTimeout(() => save(sp.get('q')), 300); }` },
    { name: "unrelated callee", code: `${HEAD}function F() { const sp = useSearchParams(); schedule(() => save(sp.get('q')), 300); }` },
    { name: "shadowed binding inside callback", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout((sp) => save(sp.get('q')), 300); }` },
    { name: "parameter as the callback", code: `${HEAD}function F() { const sp = useSearchParams(); function later(run) { setTimeout(run, 300); save(sp.get('q')); } later(flush); }` },
    { name: "test file", filename: "filters.test.tsx", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout(() => save(sp.get('q')), 300); }` },
  ],
  invalid: [
    { name: "setTimeout reads binding", code: `${HEAD}function F() { const sp = useSearchParams(); const r = useRouter(); const go = () => setTimeout(() => { r.replace('?' + sp.toString()); }, 300); }`, errors: stale },
    { name: "debounce wrapper", code: `${HEAD}function F() { const sp = useSearchParams(); const apply = debounce((value) => { save(sp.get('a'), value); }, 300); }`, errors: stale },
    { name: "window setTimeout", code: `${HEAD}function F() { const sp = useSearchParams(); window.setTimeout(() => save(sp.get('q')), 300); }`, errors: stale },
    { name: "named callback in the component", code: `${HEAD}function F() { const sp = useSearchParams(); const flush = () => save(sp.get('q')); setTimeout(flush, 300); }`, errors: stale },
    { name: "function declaration callback", code: `${HEAD}function F() { const sp = useSearchParams(); function flush() { save(sp.get('q')); } setTimeout(flush, 300); }`, errors: stale },
    { name: "read in a nested closure", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout(() => { items.forEach((i) => save(sp.get(i))); }, 300); }`, errors: stale },
    { name: "namespace hook", code: "import * as nav from 'next/navigation';\nfunction F() { const sp = nav.useSearchParams(); setTimeout(() => save(sp.get('q')), 300); }", errors: stale },
    { name: "assertion around the binding", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout(() => save((sp as URLSearchParams).get('q')), 300); }`, errors: stale },
    { name: "effect without the dependency", code: `${HEAD}function F() { const sp = useSearchParams(); useEffect(() => { setTimeout(() => save(sp.get('q')), 300); }, []); }`, errors: stale },
    { name: "one report per binding", code: `${HEAD}function F() { const sp = useSearchParams(); setTimeout(() => { save(sp.get('a')); save(sp.get('b')); }, 300); }`, errors: stale },
    { name: "setInterval", code: `${HEAD}function F() { const sp = useSearchParams(); setInterval(() => save(sp.get('q')), 300); }`, errors: stale },
    { name: "window setInterval", code: `${HEAD}function F() { const sp = useSearchParams(); window.setInterval(() => save(sp.get('q')), 300); }`, errors: stale },
    { name: "configured helper", options: [{ debounceFunctions: ["later"] }], code: `${HEAD}function F() { const sp = useSearchParams(); later(() => save(sp.get('q')), 300); }`, errors: stale },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-stale-search-params-in-timer"])).resolves.toBeGreaterThan(0);
});
