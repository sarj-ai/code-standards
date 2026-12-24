import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-zustand-unselected-store.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const flagged = [{ messageId: "noZustandUnselectedStore" }];
const unmemoized = [{ messageId: "noZustandUnmemoizedSelector" }];

const TEMP = mkdtempSync(join(tmpdir(), "zustand-package-"));
afterAll(() => {
  rmSync(TEMP, { recursive: true, force: true });
});

function packageFile(name: string, dependencies: Record<string, string>): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), JSON.stringify({ dependencies }));
  return join(directory, "src/header.tsx");
}

const ZUSTAND = packageFile("zustand", { zustand: "5" });
const CONTEXT_ONLY = packageFile("context-only", { react: "19" });

ruleTester({ lang: "tsx" }).run("no-zustand-unselected-store", rule, withDefaults({ filename: ZUSTAND }, {
  valid: [
    { name: "same-file store with atomic selector", code: "import { create } from 'zustand'; const useAuthStore = create(() => ({ user: null })); const user = useAuthStore((s) => s.user);" },
    { name: "same-file curried store with selector", code: "import { create } from 'zustand'; const useAuthStore = create<{ user: string | null }>()(() => ({ user: null })); const user = useAuthStore((s) => s.user);" },
    { name: "imported store hook with selector", code: "import { useAuthStore } from '@/stores/auth'; const user = useAuthStore((s) => s.user);" },
    { name: "imported store hook with useShallow", code: "import { useAuthStore } from '@/stores/auth'; import { useShallow } from 'zustand/react/shallow'; const slice = useAuthStore(useShallow((s) => ({ user: s.user })));" },
    { name: "imported store hook with custom equality function and object selector", code: "import { useAuthStore } from '@/stores/auth'; import { shallow } from 'zustand/shallow'; const slice = useAuthStore((s) => ({ user: s.user }), shallow);" },
    { name: "zustand useStore with atomic selector", code: "import { useStore } from 'zustand'; const user = useStore(authStore, (s) => s.user);" },
    { name: "zustand useStore with useShallow", code: "import { useStore } from 'zustand'; import { useShallow } from 'zustand/react/shallow'; const slice = useStore(authStore, useShallow((s) => s.items.filter((i) => i.active)));" },
    { name: "zustand useStoreWithEqualityFn with custom equality function", code: "import { useStoreWithEqualityFn } from 'zustand/traditional'; import { shallow } from 'zustand/shallow'; const ids = useStoreWithEqualityFn(authStore, (s) => Object.keys(s.byId), shallow);" },
    { name: "static getState read", code: "import { useAuthStore } from '@/stores/auth'; const state = useAuthStore.getState();" },
    { name: "wrapper hook from store module", code: "import { useAuth } from '@/stores/auth'; const auth = useAuth();" },
    { name: "non-zustand external package useStore", code: "import { useStore } from 'react-redux'; const store = useStore();" },
    { name: "test file", filename: "src/stores/auth.test.ts", code: "import { useAuthStore } from '@/stores/auth'; const state = useAuthStore();" },
    { name: "context hook from a store module in a package without zustand", filename: CONTEXT_ONLY, code: "import { useAppStore } from '@/context/app-store'; const { ready, room } = useAppStore();" },
  ],
  invalid: [
    { name: "same-file create store without selector", code: "import { create } from 'zustand'; const useAuthStore = create(() => ({ user: null })); const { user } = useAuthStore();", errors: flagged },
    { name: "same-file curried create store without selector", code: "import { create } from 'zustand'; const useSession = create<{ id: string }>()(() => ({ id: '' })); const state = useSession();", errors: flagged },
    { name: "same-file createWithEqualityFn store without selector", code: "import { createWithEqualityFn } from 'zustand/traditional'; const useCounter = createWithEqualityFn(() => ({ count: 0 })); const state = useCounter();", errors: flagged },
    { name: "imported store from @/stores/ path without selector", code: "import { useAuthStore } from '@/stores/auth'; const { user } = useAuthStore();", errors: flagged },
    { name: "imported store from relative .store file without selector", code: "import { useSessionStore } from './session.store'; const state = useSessionStore();", errors: flagged },
    { name: "default imported store hook without selector", code: "import useThemeStore from '../store/theme'; const state = useThemeStore();", errors: flagged },
    { name: "arrow selector returning fresh object literal without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const slice = useAuthStore((s) => ({ user: s.user, role: s.role }));", errors: unmemoized },
    { name: "arrow selector returning fresh array literal without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const [user, role] = useAuthStore((s) => [s.user, s.role]);", errors: unmemoized },
    { name: "block-body selector returning fresh object literal without useShallow", code: "import { create } from 'zustand'; const useAuthStore = create(() => ({ user: null, role: null })); const slice = useAuthStore((s) => { return { user: s.user }; });", errors: unmemoized },
    { name: "zustand useStore without selector", code: "import { useStore } from 'zustand'; const state = useStore(authStore);", errors: flagged },
    { name: "zustand useStore with fresh object selector", code: "import { useStore } from 'zustand'; const slice = useStore(authStore, (s) => ({ user: s.user }));", errors: unmemoized },
    { name: "selector returning array filter result without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const active = useAuthStore((s) => s.items.filter((item) => item.active));", errors: unmemoized },
    { name: "selector returning array map result without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const ids = useAuthStore((s) => s.items.map((item) => item.id));", errors: unmemoized },
    { name: "selector returning Object.keys without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const keys = useAuthStore((s) => Object.keys(s.byId));", errors: unmemoized },
    { name: "selector returning Object.assign fresh object without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const merged = useAuthStore((s) => Object.assign({}, s.a, s.b));", errors: unmemoized },
    { name: "selector returning Array.from without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const list = useAuthStore((s) => Array.from(s.selected));", errors: unmemoized },
    { name: "selector returning fresh object inside conditional expression", code: "import { useAuthStore } from '@/stores/auth'; const slice = useAuthStore((s) => (s.ready ? { user: s.user } : null));", errors: unmemoized },
    { name: "block-body selector returning fresh array inside if branch", code: "import { useAuthStore } from '@/stores/auth'; const slice = useAuthStore((s) => { if (s.ready) return [s.user]; return null; });", errors: unmemoized },
    { name: "selector returning nullish-coalesced fresh array literal without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const items = useAuthStore((s) => s.items ?? []);", errors: unmemoized },
    { name: "selector returning logical-or fresh object literal without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const cfg = useAuthStore((s) => s.config || {});", errors: unmemoized },
    { name: "selector returning fresh Set instance without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const ids = useAuthStore((s) => new Set(s.ids));", errors: unmemoized },
    { name: "selector returning fresh Map instance without useShallow", code: "import { useAuthStore } from '@/stores/auth'; const map = useAuthStore((s) => new Map(s.entries));", errors: unmemoized },
    { name: "zustand useStore without selector in a package that inherits zustand", filename: CONTEXT_ONLY, code: "import { useStore } from 'zustand'; const state = useStore(authStore);", errors: flagged },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-zustand-unselected-store"])).resolves.toBeGreaterThan(0);
});
