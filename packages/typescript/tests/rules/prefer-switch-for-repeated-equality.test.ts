import rule from "../../src/rules/prefer-switch-for-repeated-equality.js";
import { FIXTURES, RuleTester, ruleTester, typed, untyped } from "./_tester.js";

const RULE_TESTER = new RuleTester({ eslintCompat: true, languageOptions: { parserOptions: { lang: "ts" } } });

RULE_TESTER.run("prefer-switch-for-repeated-equality", rule, untyped({
  valid: [
    { name: "keeps dynamic case getters and selector mutation", code: "function dispatch(kind) { if (kind === Kind.A) a(); else if (Kind.B === kind) b(); else if (kind === Kind.C) c(); }" },
    { name: "keeps unresolved case constants", code: "function dispatch(kind) { if (kind === STATUS_A) a(); else if (STATUS_B === kind) b(); else if (kind === STATUS_C) c(); }" },
    { name: "keeps unowned global selector reads", code: "if (kind === 'a') a(); else if ('b' === kind) b(); else if (kind === 'c') c();" },
    { name: "does not collapse repeated effectful selector evaluation", code: "if (next() === 'a') a(); else if (next() === 'b') b(); else if (next() === 'c') c();" },
    { name: "does not collapse a selector with an observable getter", code: "if (state.kind === 'a') a(); else if (state.kind === 'b') b(); else if (state.kind === 'c') c();" },
    { name: "does not collapse indexed selector reads", code: "if (state[key] === 'a') a(); else if (state[key] === 'b') b(); else if (state[key] === 'c') c();" },
    "if (kind === 'a') a(); else if (kind === 'b') b();",
    "if (kind === 'a') a(); else if (other === 'b') b(); else if (kind === 'c') c();",
    "if (score > 90) a(); else if (score > 80) b(); else if (score > 70) c();",
    "switch (kind) { case 'a': a(); break; case 'b': b(); break; case 'c': c(); break; }",
  ],
  invalid: [
    {
      name: "keeps CRLF throughout a rewritten equality chain",
      code: "function pick(x: string) {\r\nif (x === 'a') return 1; else if (x === 'b') return 2; else if (x === 'c') return 3; else return 0;\r\n}",
      output: "function pick(x: string) {\r\nswitch (x) {\r\ncase 'a': { return 1; }\r\ncase 'b': { return 2; }\r\ncase 'c': { return 3; }\r\ndefault: { return 0; }\r\n}\r\n}",
      errors: [{ messageId: "preferSwitch" }],
    },
    { name: "fixes terminating branches with an explicit final else", code: "function dispatch(kind: string): number { if (kind === 'a') return 1; else if (kind === 'b') return 2; else if (kind === 'c') return 3; else return 0; }", output: "function dispatch(kind: string): number { switch (kind) {\ncase 'a': { return 1; }\ncase 'b': { return 2; }\ncase 'c': { return 3; }\ndefault: { return 0; }\n} }", errors: [{ messageId: "preferSwitch" }] },
    { name: "does not add unreachable breaks after never-returning calls", code: "declare function fail(): never; function dispatch(kind: string) { if (kind === 'a') fail(); else if (kind === 'b') fail(); else if (kind === 'c') fail(); }", output: null, errors: [{ messageId: "preferSwitch" }] },
    { name: "does not add unreachable breaks after infinite loops", code: "function dispatch(kind: string) { if (kind === 'a') while (true) {} else if (kind === 'b') return 1; else if (kind === 'c') return 2; }", output: null, errors: [{ messageId: "preferSwitch" }] },
    {
      code: "function dispatch(kind) { if (kind === 'a') a(); else if ('b' === kind) b(); else if (kind === 'c') c(); else fallback(); }", output: null,
      errors: [{ messageId: "preferSwitch", data: { discriminant: "kind" } }],
    },
  ],
}));

RULE_TESTER.run("prefer-switch native discriminant identity", rule, untyped({
  valid: [
    { name: "different-discriminants", code: "function probe(kind){const other=\"other\";if(kind==='a')return 1;else if(other==='b')return 2;else if(kind==='c')return 3;return 0;}\nconsole.log(JSON.stringify([\"a\",\"b\",\"c\",\"d\"].map(probe)));" },
    { name: "loose-comparison", code: "function probe(kind){if(kind=='a')return 1;else if(kind=='b')return 2;else if(kind=='c')return 3;return 0;}\nconsole.log(JSON.stringify([\"a\",\"b\",\"c\",\"d\"].map(probe)));" },
  ],
  invalid: [
    { name: "plain", code: "function probe(kind){if(kind==='a')return 1;else if(kind==='b')return 2;else if(kind==='c')return 3;return 0;}\nconsole.log(JSON.stringify([\"a\",\"b\",\"c\",\"d\"].map(probe)));", output: null, errors: [{ messageId: "preferSwitch" }] },
    { name: "escaped-first", code: "function probe(kind){if(\\u006bind==='a')return 1;else if(kind==='b')return 2;else if(kind==='c')return 3;return 0;}\nconsole.log(JSON.stringify([\"a\",\"b\",\"c\",\"d\"].map(probe)));", output: null, errors: [{ messageId: "preferSwitch" }] },
    { name: "escaped-middle", code: "function probe(kind){if(kind==='a')return 1;else if(\\u006bind==='b')return 2;else if(kind==='c')return 3;return 0;}\nconsole.log(JSON.stringify([\"a\",\"b\",\"c\",\"d\"].map(probe)));", output: null, errors: [{ messageId: "preferSwitch" }] },
  ],
}));

const TYPED_TESTER = ruleTester({ cwd: FIXTURES });

TYPED_TESTER.run("prefer-switch preserves TypeScript exhaustiveness", rule, typed({
  valid: [],
  invalid: [
    { name: "preserves a finite-domain implicit unmatched return path", code: "function probe(kind: 'a' | 'b' | 'c'): number { if (kind === 'a') return 1; else if (kind === 'b') return 2; else if (kind === 'c') return 3; return 0; }", output: null, errors: [{ messageId: "preferSwitch" }] },
    { name: "preserves flow narrowing to a finite domain", code: "function probe(kind: string): number { if (kind !== 'a' && kind !== 'b' && kind !== 'c') return 0; if (kind === 'a') return 1; else if (kind === 'b') return 2; else if (kind === 'c') return 3; return 4; }", output: null, errors: [{ messageId: "preferSwitch" }] },
    { name: "fixes a proven open string domain without changing exhaustiveness", code: "function probe(kind: string): number { if (kind === 'a') return 1; else if (kind === 'b') return 2; else if (kind === 'c') return 3; return 0; }", output: "function probe(kind: string): number { switch (kind) {\ncase 'a': { return 1; }\ncase 'b': { return 2; }\ncase 'c': { return 3; }\n} return 0; }", errors: [{ messageId: "preferSwitch" }] },
  ],
}));

ruleTester().run("terminal-sibling-dispatch", rule, {
  valid: [
    "function render(kind: string) { if (kind === 'a') return 1; if (kind === 'b') return 2; }",
    "function render(item: { kind: string }) { if (item.kind === 'a') return 1; if (item.kind === 'b') return 2; if (item.kind === 'c') return 3; }",
    "function render(kind: string) { if (kind === 'a') read(); if (kind === 'b') return 2; if (kind === 'c') return 3; }",
    "function render(kind: string) { if (kind === 'a') return 1; if (kind === 'b') return 2; if (kind === 'b') return 3; }",
  ],
  invalid: [
    {
      code: "function render(kind: string) { if (kind === 'a') return 1; if ('b' === kind) return 2; if (kind === 'c') throw new Error(kind); return 0; }",
      output: null,
      errors: [{ messageId: "preferDispatchSwitch" }],
    },
    {
      name: "visits a three-arm dispatch inside a shorter block",
      code: "function render(kind: string) { { if (kind === 'a') return 1; if ('b' === kind) return 2; if (kind === 'c') return 3; } }",
      output: null,
      errors: [{ messageId: "preferDispatchSwitch" }],
    },
  ],
});
