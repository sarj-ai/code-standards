/** @fileoverview no-form-get-values-in-render — the documentation and executable examples of `@sarj/no-form-get-values-in-render`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_FORM_GET_VALUES_IN_RENDER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Read react-hook-form values during render from `useWatch`, not `getValues()`.",
  rationale:
    "`getValues()` reads the form once and subscribes to nothing. React Compiler caches the call on the identity of `getValues` or the form object, and neither ever changes, so a compiled component keeps showing the first read while the user types. A `useWatch()` call beside it re-renders the component but does not refresh the cached read. Tests that run without the compiler pass, so the fault first shows in a production build.",
  remediation:
    "Render the value `useWatch` returns: `const name = useWatch({ control, name: \"name\" })`. Keep `getValues()` for event handlers, effects and submit code. `useWatch({ control })` returns the whole form. A `\"use no memo\"` directive leaves only its own function uncompiled: the nested objects `getValues()` returns change in place, so pass a `structuredClone` of them to compiled code, never the objects themselves. There is no autofix because the watched fields and their types belong to the feature.",
  category: "correctness",
  limitations: [
    "Only files that import from `react-hook-form` are inspected, so a form object typed through a project alias in another file is missed.",
    "A read is reported when it stands in the body of a function named like a component or hook, in an inline callback of an array method such as `map` there, or in any `useMemo` callback. A named helper or an immediately invoked function called during render is not followed.",
    "The call is recognised by the name `getValues`, also as a method and when destructured under another name. The form object is not traced to `useForm`.",
    "Not reported: a read inside the arguments of `useState`, `useRef` or `useForm`, which keep the first value on purpose, and a function or module with the `\"use no memo\"` directive. A hook with the directive that returns `getValues()` still leaves its compiled callers with old nested values.",
  ],
  examples: [
    {
      id: "accepts-watched-value",
      title: "The rendered value comes from useWatch",
      outcome: "no-match",
      files: [{
        path: "profile-form.tsx",
        source: `import { useForm, useWatch } from "react-hook-form";

export function ProfileForm({ save }: { save: (values: { name: string }) => void }) {
  const { control, getValues, register } = useForm({ defaultValues: { name: "" } });
  const name = useWatch({ control, name: "name" });
  return (
    <form onSubmit={() => { save(getValues()); }}>
      <input {...register("name")} />
      <p>{name}</p>
    </form>
  );
}
`,
      }],
      focusPath: "profile-form.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-read-in-render",
      title: "A compiled component keeps the first read",
      outcome: "match",
      files: [{
        path: "profile-form.tsx",
        source: `import { useForm, useWatch } from "react-hook-form";

export function ProfileForm() {
  const { control, getValues, register } = useForm({ defaultValues: { name: "" } });
  useWatch({ control });
  const values = getValues();
  return (
    <form>
      <input {...register("name")} />
      <p>{values.name}</p>
    </form>
  );
}
`,
      }],
      focusPath: "profile-form.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
