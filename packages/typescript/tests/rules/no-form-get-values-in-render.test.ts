import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-form-get-values-in-render.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/profile-form.tsx";
const errors = [{ messageId: "noFormGetValuesInRender" }];
const inForm = (body: string, name = "ProfileForm", directive = ""): string => `import { useMemo, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
export function ${name}({ save }) {${directive}
  const form = useForm({ defaultValues: { name: "" } });
  const { control, getValues, getValues: read } = form;
  ${body}
}`;

ruleTester().run("no-form-get-values-in-render", rule, {
  valid: [
    { name: "the value useWatch returns", filename, code: inForm("const name = useWatch({ control, name: \"name\" }); return <p>{name}</p>;") },
    { name: "a read in an event handler", filename, code: inForm("return <button onClick={() => save(getValues())}>Save</button>;") },
    { name: "a read in a named handler", filename, code: inForm("const submit = () => { save(form.getValues(\"name\")); }; return <button onClick={submit}>Save</button>;") },
    { name: "a read in an effect", filename, code: inForm("useEffect(() => { save(read()); }, [read, save]); return null;") },
    { name: "the initial value of state", filename, code: inForm("const [first] = useState(getValues(\"name\")); return <p>{first}</p>;") },
    { name: "the initial value of a ref", filename, code: inForm("const first = useRef(form.getValues()); return <p>{save(first)}</p>;") },
    { name: "a component that opts out of the compiler", filename, code: inForm("useWatch({ control }); return <p>{getValues().name}</p>;", "ProfileForm", "\"use no memo\";") },
    { name: "a component that opts out under the older directive", filename, code: inForm("return <p>{getValues().name}</p>;", "ProfileForm", "\"use no forget\";") },
    { name: "part of the initial value of state", filename, code: inForm("const [first] = useState(getValues(\"name\") ?? save(getValues().name)); return <p>{first}</p>;") },
    { name: "the default values of another form", filename, code: inForm("const child = useForm({ defaultValues: form.getValues() }); return <p>{save(child)}</p>;") },
    { name: "a map callback in an event handler", filename, code: inForm("return <button onClick={() => save([1].map(() => getValues()))}>Save</button>;") },
    { name: "a callback given to an unknown wrapper", filename, code: "import { useForm } from \"react-hook-form\";\nexport function ProfileForm({ debounce }) { const form = useForm(); const Save = debounce(() => form.getValues()); return <button onClick={Save}>Save</button>; }" },
    { name: "a module that opts out of the compiler", filename, code: `"use no memo";\n${inForm("return <p>{getValues().name}</p>;")}` },
    { name: "a helper that is neither component nor hook", filename, code: inForm("return <p>{getValues().name}</p>;", "buildPayload") },
    { name: "a file without react-hook-form", filename, code: "export function Total({ store }) { return <p>{store.getValues().length}</p>; }" },
    { name: "another method of the form", filename, code: inForm("return <p>{form.getFieldState(\"name\").isDirty}</p>;") },
    { name: "a test file", filename: "src/components/profile-form.test.tsx", code: inForm("return <p>{getValues().name}</p>;") },
  ],
  invalid: [
    { name: "a destructured read in the body", filename, code: inForm("useWatch({ control }); const values = getValues(); return <p>{values.name}</p>;"), errors: [{ messageId: "noFormGetValuesInRender", line: 6, column: 41 }] },
    { name: "a method read in JSX", filename, code: inForm("return <p>{form.getValues(\"name\")}</p>;"), errors },
    { name: "a read under another name", filename, code: inForm("return <p>{read().name}</p>;"), errors },
    { name: "a read in a hook", filename, code: inForm("return getValues().name;", "useProfileName"), errors },
    { name: "a read in a useMemo callback", filename, code: inForm("const name = useMemo(() => getValues().name, [getValues]); return <p>{name}</p>;"), errors },
    { name: "a useMemo callback in a component that opts out", filename, code: inForm("const name = useMemo(() => getValues().name, [getValues]); return <p>{name}</p>;", "ProfileForm", "\"use no memo\";"), errors },
    { name: "a map callback in render", filename, code: inForm("return <ul>{[\"name\"].map((field) => <li key={field}>{getValues(field)}</li>)}</ul>;"), errors },
    { name: "an optional call", filename, code: inForm("return <p>{form?.getValues()?.name}</p>;"), errors },
    { name: "each read is reported", filename, code: inForm("return <p>{getValues(\"name\")}{form.getValues(\"name\")}</p>;"), errors: [...errors, ...errors] },
    { name: "a read after useState that is not its initial value", filename, code: inForm("const [open] = useState(false); return <p>{open ? getValues().name : null}</p>;"), errors },
    {
      name: "a form passed as a prop to a wrapped arrow component",
      filename,
      code: "import { memo } from \"react\";\nimport type { UseFormReturn } from \"react-hook-form\";\nexport const Summary = memo(({ form }: { form: UseFormReturn }) => <p>{form.getValues().name}</p>);",
      errors,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-form-get-values-in-render"])).resolves.toBeGreaterThan(0);
});
