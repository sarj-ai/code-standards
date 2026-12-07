import rule from "../../src/rules/prefer-required-prerequisite.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "prerequisite" } as const;
const CHECKED = "function read(store?: Store) { if (!store) throw new Error('required'); return store.read(); }";

ruleTester().run("prefer-required-prerequisite", rule, {
  valid: [
    "function read(store: Store) { return store.read(); }",
    "function checked(store?: Store) { if (!store) throw new Error('required'); return store; }",
    "function requirePlan(plan: Plan | null): void { if (plan === null) throw new Error('required'); if (!valid(plan)) throw new Error('invalid'); }",
    "export function ledger(ns: DurableObjectNamespace<Ledger> | undefined) { if (ns === undefined) throw new Error('binding required'); return ns.getByName('ledger'); }",
    "function read(store?: Store | null) { if (store === undefined) throw new Error('required'); return store?.read(); }",
    "function read(store?: Store) { if (!store) return ''; return store.read(); }",
    "function read(store?: Store) { if (!store) { if (enabled) throw new Error('required'); } return ''; }",
    "function read(store?: Store) { if (!store) throw new Error('required'); store = current; return store.read(); }",
    "function read(store?: Store, Error: AppError = missing) { if (!store) throw new Error('required'); return store.read(); }",
    "function read(store?: string) { if (!store) throw new Error('required'); return store.trim(); }",
    "class Reader implements ReadOperation { read(store?: Store) { if (!store) throw new Error('required'); return store.read(); } }",
    { filename: "src/read.test.ts", code: CHECKED },
  ],
  invalid: [
    { code: CHECKED, errors: [ERROR] },
    { code: "function read(store: Store | null) { if (null === store) { throw new TypeError('required'); } return store.read(); }", errors: [ERROR] },
    { code: "const read = (store: Store | undefined) => { if (undefined === store) throw new Error('required'); return store.read(); };", errors: [ERROR] },
    { code: "function read(store?: Store | null) { if (store == null) throw new Error('required'); return store.read(); }", errors: [ERROR] },
  ],
});
