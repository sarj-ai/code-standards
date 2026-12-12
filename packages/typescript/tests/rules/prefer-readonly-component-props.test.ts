import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-readonly-component-props.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-readonly-component-props", rule, {
  valid: [
    {
      name: "accepts exported interface with readonly props",
      filename: "src/button.tsx",
      code: "export interface ButtonProps { readonly label: string; readonly onClick?: () => void; }",
    },
    {
      name: "accepts Readonly-wrapped exported Props type",
      filename: "src/button.tsx",
      code: "export type ButtonProps = Readonly<{ label: string; disabled?: boolean }>;",
    },
    {
      name: "accepts Readonly-wrapped component parameter type",
      filename: "src/card.tsx",
      code: "interface CardInput { title: string; } export function Card(props: Readonly<CardInput>) { return <div>{props.title}</div>; }",
    },
    {
      name: "ignores non-Props non-component interfaces",
      filename: "src/state.ts",
      code: "export interface MutableCounter { count: number; }",
    },
    {
      name: "skips test files",
      filename: "src/button.test.tsx",
      code: "export interface ButtonProps { label: string; }",
    },
  ],
  invalid: [
    {
      name: "reports and autofixes mutable exported *Props interface",
      filename: "src/button.tsx",
      code: "export interface ButtonProps { label: string; readonly count: number; }",
      output: "export interface ButtonProps { readonly label: string; readonly count: number; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "label" } }],
    },
    {
      name: "reports and autofixes mutable exported *Props type literal",
      filename: "src/button.tsx",
      code: "export type ButtonProps = { label: string; disabled?: boolean };",
      output: "export type ButtonProps = { readonly label: string; readonly disabled?: boolean };",
      errors: [
        { messageId: "mutableComponentProp", data: { name: "label" } },
        { messageId: "mutableComponentProp", data: { name: "disabled" } },
      ],
    },
    {
      name: "reports and autofixes non-*Props interface used by JSX component",
      filename: "src/card.tsx",
      code: "interface CardInput { title: string; } export function Card({ title }: CardInput) { return <div>{title}</div>; }",
      output: "interface CardInput { readonly title: string; } export function Card({ title }: CardInput) { return <div>{title}</div>; }",
      errors: [{ messageId: "mutableComponentProp", data: { name: "title" } }],
    },
    {
      name: "reports and autofixes inline props type literal on JSX arrow component",
      filename: "src/badge.tsx",
      code: "export const Badge = ({ text }: { text: string }) => <span>{text}</span>;",
      output: "export const Badge = ({ text }: { readonly text: string }) => <span>{text}</span>;",
      errors: [{ messageId: "mutableComponentProp", data: { name: "text" } }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-readonly-component-props"])).resolves.toBeGreaterThan(0);
});
