import { createRequire } from "node:module";

import { ruleTester, type RuleTester } from "./rules/_tester.js";

const require = createRequire(import.meta.url);
const { default: plugin } = require("../dist/testing-library.js") as {
  default: { rules: Record<string, Parameters<RuleTester["run"]>[1]> };
};
const RULE_NAME = "prefer-presence-queries";
const rule = plugin.rules[RULE_NAME];
if (!rule) throw new Error(`Missing upstream rule ${RULE_NAME}`);

const test = (assertion: string) => `import { screen } from "@testing-library/react";\nit("renders", () => { ${assertion} });`;

ruleTester({ lang: "tsx" }).run(RULE_NAME, rule, {
  valid: [
    { name: "accepts getBy when the assertion reads from the found element", code: test('expect(screen.getByRole("button").closest("[inert]")).toBeNull();') },
    { name: "accepts getBy when an attribute of the found element is absent", code: test('expect(screen.getByText("Case").getAttribute("dir")).toBeNull();') },
    { name: "accepts getBy when the read goes through a type assertion", code: test('expect((screen.getByText("Case") as HTMLElement).closest("a")).toBeNull();') },
    { name: "accepts getBy when the read goes through a non-null assertion", code: test('expect(screen.getByText("Case")!.closest("a")).toBeNull();') },
    { name: "accepts getAllBy when the assertion reads from one found element", code: test('expect(screen.getAllByRole("row")[0]!.closest("a")).toBeNull();') },
    { name: "accepts getAllBy when the element is picked with at()", code: test('expect(screen.getAllByRole("row").at(0)?.closest("a")).toBeNull();') },
    { name: "accepts getBy when the member is read by its string name", code: test('expect(screen.getByText("Case")["ariaLabel"]).toBeNull();') },
    { name: "accepts queryBy for an absent element", code: test('expect(screen.queryByRole("button")).toBeNull();') },
    { name: "accepts getBy for a present element", code: test('expect(screen.getByRole("button")).toBeTruthy();') },
  ],
  invalid: [
    {
      name: "reports getBy when the element itself must be absent",
      code: test('expect(screen.getByRole("button")).toBeNull();'),
      output: test('expect(screen.queryByRole("button")).toBeNull();'),
      errors: [{ messageId: "wrongAbsenceQuery" }],
    },
    {
      name: "reports getAllBy when an indexed element must be absent",
      code: test('expect(screen.getAllByRole("button")[0]).toBeNull();'),
      output: test('expect(screen.queryAllByRole("button")[0]).toBeNull();'),
      errors: [{ messageId: "wrongAbsenceQuery" }],
    },
    {
      name: "reports getAllBy when the list itself must be empty",
      code: test('expect(screen.getAllByRole("button").length).toBeFalsy();'),
      output: test('expect(screen.queryAllByRole("button").length).toBeFalsy();'),
      errors: [{ messageId: "wrongAbsenceQuery" }],
    },
    {
      name: "reports getAllBy when an element picked with at() must be absent",
      code: test('expect(screen.getAllByRole("button").at(0)).toBeNull();'),
      output: test('expect(screen.queryAllByRole("button").at(0)).toBeNull();'),
      errors: [{ messageId: "wrongAbsenceQuery" }],
    },
    {
      name: "reports queryBy when the element must be present",
      code: test('expect(screen.queryByRole("button")).not.toBeNull();'),
      output: test('expect(screen.getByRole("button")).not.toBeNull();'),
      errors: [{ messageId: "wrongPresenceQuery" }],
    },
    {
      name: "reports queryBy when the assertion reads from an element that must be present",
      code: test('expect(screen.queryByRole("button")?.textContent).not.toBeNull();'),
      output: test('expect(screen.getByRole("button")?.textContent).not.toBeNull();'),
      errors: [{ messageId: "wrongPresenceQuery" }],
    },
  ],
});
