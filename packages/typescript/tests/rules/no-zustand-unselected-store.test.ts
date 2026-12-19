import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-zustand-unselected-store.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noZustandUnselectedStore" }];
const unmemoized = [{ messageId: "noZustandUnmemoizedSelector" }];

ruleTester().run("no-zustand-unselected-store", rule, {
  valid: [
    { name: "same-file store with atomic selector", code: "import { create } from 'zustand'; const useAuthStore = create(() => ({ user: null })); const user = useAuthStore((s) => s.user);" },
    { name: "same-file curried store with selector", code: "import { create } from 'zustand'; const useAuthStore = create<{ user: string | null }>()(() => ({ user: null })); const user = useAuthStore((s) => s.user);" },
    { name: "imported store hook with selector", code: "import { useAuthStore } from '@/stores/auth'; const user = useAuthStore((s) => s.user);" },
    { name: "imported store hook with useShallow", code: "import { useAuthStore } from '@/stores/auth'; import { useShallow } from 'zustand/react/shallow'; const slice = useAuthStore(useShallow((s) => ({ user: s.user })));" },
    { name: "imported store hook with custom equality function and object selector", code: "import { useAuthStore } from '@/stores/auth'; import { shallow } from 'zustand/shallow'; const slice = useAuthStore((s) => ({ user: s.user }), shallow);" },
    { name: "static getState read", code: "import { useAuthStore } from '@/stores/auth'; const state = useAuthStore.getState();" },
    { name: "wrapper hook from store module", code: "import { useAuth } from '@/stores/auth'; const auth = useAuth();" },
    { name: "non-zustand external package useStore", code: "import { useStore } from 'react-redux'; const store = useStore();" },
    { name: "test file", filename: "src/stores/auth.test.ts", code: "import { useAuthStore } from '@/stores/auth'; const state = useAuthStore();" },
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
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-zustand-unselected-store"])).resolves.toBeGreaterThan(0);
});
