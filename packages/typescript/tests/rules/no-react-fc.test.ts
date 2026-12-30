import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-react-fc.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const JSX = { parserOptions: { lang: "tsx" as const } };
const flagged = [{ messageId: "noReactFc" }];
const flaggedTwice = [{ messageId: "noReactFc" }, { messageId: "noReactFc" }];

ruleTester({ lang: "tsx" }).run("no-react-fc", rule, withDefaults({ languageOptions: JSX }, {
  valid: [
    { name: "typed function component", code: "function Badge({ label }: { label: string }) { return <span>{label}</span>; }" },
    { name: "typed arrow component", code: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;" },
  ],
  invalid: [
    {
      name: "named FC type import with destructured props",
      code: "import type { FC } from 'react'; const Badge: FC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
    {
      name: "named FunctionComponent import with zero params",
      code: "import { FunctionComponent } from 'react'; const Badge: FunctionComponent = () => <span />;",
      output: "const Badge = () => <span />;",
      errors: flagged,
    },
    {
      name: "aliased FC import with zero params",
      code: "import type { FC as Component } from 'react'; const Badge: Component = () => <span />;",
      output: "const Badge = () => <span />;",
      errors: flagged,
    },
    {
      name: "default React.FC keeps React default import",
      code: "import React from 'react'; const Badge: React.FC = () => <span />;",
      output: "import React from 'react'; const Badge = () => <span />;",
      errors: flagged,
    },
    {
      name: "namespace React.FunctionComponent keeps namespace import",
      code: "import * as R from 'react'; const Badge: R.FunctionComponent = () => <span />;",
      output: "import * as R from 'react'; const Badge = () => <span />;",
      errors: flagged,
    },
    {
      name: "global React.FC with inline props",
      code: "const Badge: React.FC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
    {
      name: "unparenthesized single arrow param wrapped with props type",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = p => <span>{p.label}</span>;",
      output: "interface Props { label: string }\nconst Badge = (p: Props) => <span>{p.label}</span>;",
      errors: flagged,
    },
    {
      name: "async unparenthesized single arrow param wrapped with props type",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = async p => <span>{p.label}</span>;",
      output: "interface Props { label: string }\nconst Badge = async (p: Props) => <span>{p.label}</span>;",
      errors: flagged,
    },
    {
      name: "parenthesized single identifier param",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = (props) => <span>{props.label}</span>;",
      output: "interface Props { label: string }\nconst Badge = (props: Props) => <span>{props.label}</span>;",
      errors: flagged,
    },
    {
      name: "function expression with single identifier param",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = function (props) { return <span>{props.label}</span>; };",
      output: "interface Props { label: string }\nconst Badge = function (props: Props) { return <span>{props.label}</span>; };",
      errors: flagged,
    },
    {
      name: "named function expression with destructured param",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = function BadgeImpl({ label }) { return <span>{label}</span>; };",
      output: "interface Props { label: string }\nconst Badge = function BadgeImpl({ label }: Props) { return <span>{label}</span>; };",
      errors: flagged,
    },
    {
      name: "zero params with Record<string, never>",
      code: "import type { FC } from 'react';\n\nconst Divider: FC<Record<string, never>> = () => <hr />;",
      output: "const Divider = () => <hr />;",
      errors: flagged,
    },
    {
      name: "non-exported component used in self-closing and empty JSX tags",
      code: "import type { FC } from 'react';\n\ninterface Props { label: string }\n\nconst Badge: FC<Props> = ({ label }) => <span>{label}</span>;\n\nexport function Page() {\n  return <><Badge label=\"a\" /><Badge label=\"b\"></Badge></>;\n}\n",
      output: "interface Props { label: string }\n\nconst Badge = ({ label }: Props) => <span>{label}</span>;\n\nexport function Page() {\n  return <><Badge label=\"a\" /><Badge label=\"b\"></Badge></>;\n}\n",
      errors: flagged,
    },
    {
      name: "removes only FC specifier when other named specifiers exist first",
      code: "import { FC, useState } from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };",
      output: "import { useState } from 'react';\nconst Badge = () => { const [n] = useState(0); return <span>{n}</span>; };",
      errors: flagged,
    },
    {
      name: "removes only FC specifier when last named specifier without trailing comma",
      code: "import { useState, FC } from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };",
      output: "import { useState } from 'react';\nconst Badge = () => { const [n] = useState(0); return <span>{n}</span>; };",
      errors: flagged,
    },
    {
      name: "removes only inline type FC specifier from value import",
      code: "import { useState, type FC } from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };",
      output: "import { useState } from 'react';\nconst Badge = () => { const [n] = useState(0); return <span>{n}</span>; };",
      errors: flagged,
    },
    {
      name: "removes only named block when paired with default React import",
      code: "import React, { FC } from 'react';\nconst Badge: FC = () => <span />;",
      output: "import React from 'react';\nconst Badge = () => <span />;",
      errors: flagged,
    },
    {
      name: "multiline import removes leading FC specifier line",
      code: "import {\n  FC,\n  useState,\n} from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };\n",
      output: "import {\n  useState,\n} from 'react';\nconst Badge = () => { const [n] = useState(0); return <span>{n}</span>; };\n",
      errors: flagged,
    },
    {
      name: "multiline import removes trailing FC specifier line",
      code: "import {\n  useState,\n  FC,\n} from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };\n",
      output: "import {\n  useState,\n} from 'react';\nconst Badge = () => { const [n] = useState(0); return <span>{n}</span>; };\n",
      errors: flagged,
    },
    {
      name: "multiline props and CRLF line endings preserved",
      code: "import type { FC } from 'react';\r\n\r\nconst Badge: FC<{\r\n  label: string;\r\n}> = ({\r\n  label,\r\n}) => <span>{label}</span>;\r\n",
      output: "const Badge = ({\r\n  label,\r\n}: {\r\n  label: string;\r\n}) => <span>{label}</span>;\r\n",
      errors: flagged,
    },
    {
      name: "physical-line Unicode separator inside string literal preserved",
      code: "import type { FC } from 'react';\nconst SEP = 'a\u2028b\u2029c';\nconst Badge: FC = () => <span>{SEP}</span>;\n",
      output: "const SEP = 'a\u2028b\u2029c';\nconst Badge = () => <span>{SEP}</span>;\n",
      errors: flagged,
    },
    {
      name: "multiple findings sharing FC keep import when references remain",
      code: "import type { FC } from 'react';\nconst One: FC = () => <span />;\nconst Two: FC<{ a: number }> = ({ a }) => <span>{a}</span>;\n",
      output: "import type { FC } from 'react';\nconst One = () => <span />;\nconst Two = ({ a }: { a: number }) => <span>{a}</span>;\n",
      errors: flaggedTwice,
    },
    {
      name: "multiple findings using distinct FC and FunctionComponent imports clean up both",
      recursive: true,
      code: "import type {\n  FC,\n  FunctionComponent,\n} from 'react';\nconst One: FC = () => <span />;\nconst Two: FunctionComponent = () => <div />;\n",
      output: "const One = () => <span />;\nconst Two = () => <div />;\n",
      errors: flaggedTwice,
    },
    {
      name: "bails out on directly exported component",
      code: "import type { FC } from 'react';\nexport const Badge: FC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on named re-export of component",
      code: "import type { FC } from 'react';\nconst Badge: FC = () => <span />;\nexport { Badge };",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on aliased named export of component",
      code: "import type { FC } from 'react';\nconst Badge: FC = () => <span />;\nexport { Badge as PublicBadge };",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on default export of component",
      code: "import type { FC } from 'react';\nconst Badge: FC = () => <span />;\nexport default Badge;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on export type of component",
      code: "import type { FC } from 'react';\nconst Badge: FC = () => <span />;\nexport type { Badge };",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on mutable let binding",
      code: "let Badge: React.FC = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on memo wrapper initializer",
      code: "import { memo, type FC } from 'react';\nconst Badge: FC<{ label: string }> = memo(({ label }) => <span>{label}</span>);",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on forwardRef wrapper initializer",
      code: "import { forwardRef, type FC } from 'react';\nconst Badge: FC<{ label: string }> = forwardRef(({ label }) => <span>{label}</span>);",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on conditional initializer",
      code: "declare const flag: boolean;\nconst Badge: React.FC = flag ? () => <span /> : () => <div />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on zero params when props type arg is non-empty",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on zero params when Record is locally shadowed",
      code: "type Record<K, V> = { k: K; v: V };\nconst Badge: React.FC<Record<string, never>> = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on one param when FC has no type argument",
      code: "const Badge: React.FC = (props) => <span>{String(props)}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on param with existing type annotation",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = (props: Props) => <span>{props.label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on rest parameter",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = (...args) => <span>{args.length}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on assignment pattern default parameter",
      code: "interface Props { label?: string }\nconst Badge: React.FC<Props> = ({ label } = {}) => <span>{label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on multiple parameters",
      code: "interface Props { label: string }\nconst Badge: React.FC<Props> = (props, ctx) => <span>{props.label}{String(ctx)}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on displayName member access",
      code: "const Badge: React.FC = () => <span />;\nBadge.displayName = 'Badge';",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on defaultProps member access",
      code: "const Badge: React.FC<{ label?: string }> = ({ label }) => <span>{label}</span>;\nBadge.defaultProps = { label: 'x' };",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on propTypes member access",
      code: "const Badge: React.FC = () => <span />;\nBadge.propTypes = {};",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on typeof query referencing component",
      code: "const Badge: React.FC = () => <span />;\ntype BadgeType = typeof Badge;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on non-JSX value escape",
      code: "declare function register(fn: unknown): void;\nconst Badge: React.FC = () => <span />;\nregister(Badge);",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on JSX usage passing children",
      code: "const Badge: React.FC = () => <span />;\nexport const Page = () => <Badge>Hello</Badge>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on JSX usage passing children prop",
      code: "const Badge: React.FC = () => <span />;\nexport const Page = () => <Badge children={<i />} />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comment inside removed annotation",
      code: "const Badge: /* keep */ React.FC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comment inside removed props type",
      code: "const Badge: React.FC</* keep */ { label: string }> = ({ label }) => <span>{label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comment inside removed whole import",
      code: "import type { /* keep */ FC } from 'react';\nconst Badge: FC = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on trailing comment on removed whole import line",
      code: "import type { FC } from 'react'; // keep\nconst Badge: FC = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comment adjacent to removed import specifier",
      code: "import { /* keep */ FC, useState } from 'react';\nconst Badge: FC = () => { const [n] = useState(0); return <span>{n}</span>; };",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when props type has typeof referencing parameter binding",
      code: "const label = 'x';\nconst Badge: React.FC<{ value: typeof label }> = ({ label }) => <span>{label}</span>;",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when directive comment precedes removed whole import line",
      code: "// eslint-disable-next-line some-rule -- keep directive target\nimport type { FC } from 'react';\nconst Badge: FC = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "reports on the annotated component line so eslint-disable-next-line suppresses diagnostic and autofix under oxlint",
      code: "import type { FC } from 'react';\n// eslint-disable-next-line @sarj/no-react-fc -- intentional\nconst Badge: FC = () => <span />;",
      output: "// eslint-disable-next-line @sarj/no-react-fc -- intentional\nconst Badge = () => <span />;",
      errors: [{ messageId: "noReactFc", line: 3 }],
    },
    {
      name: "bails out when eval is present in file",
      code: "const Badge: React.FC = () => <span />;\nexport const run = (s: string) => eval(s);",
      output: null,
      errors: flagged,
    },
    {
      name: "flags and autofixes legacy React.VFC annotation",
      code: "const Badge: React.VFC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
    {
      name: "flags and autofixes imported VoidFunctionComponent",
      code: "import type { VoidFunctionComponent } from 'react';\nconst Badge: VoidFunctionComponent<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
    {
      name: "flags and autofixes legacy React.SFC annotation",
      code: "const Badge: React.SFC<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
    {
      name: "flags and autofixes imported StatelessComponent",
      code: "import type { StatelessComponent } from 'react';\nconst Badge: StatelessComponent<{ label: string }> = ({ label }) => <span>{label}</span>;",
      output: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;",
      errors: flagged,
    },
  ],
}));

ruleTester({ lang: "tsx" }).run("no-react-fc", rule, {
  valid: [
    { name: "local FC type alias", code: "type FC = { id: string }; const item: FC = { id: '1' };" },
    { name: "FC imported from non-react module", code: "import type { FC } from './types'; const item: FC = {};" },
    {
      name: "local type shadows an aliased React import",
      code: "import type { FC as Component } from 'react'; function scope() { type Component = () => number; const calculate: Component = () => 1; return calculate(); }",
    },
    {
      name: "type parameter shadows a React import",
      code: "import type { FC } from 'react'; function identity<FC>(value: FC): FC { return value; }",
    },
    { name: "inline FC import from a different module", code: "type Item = import('./types').FC;" },
    { name: "inline React import of an unrelated type", code: "type Item = import('react').ReactNode;" },
    { name: "inline React module value query", code: "type Item = typeof import('react').FC;" },
    { name: "shadowed React namespace", code: "namespace React { export type FC = string; } const value: React.FC = 'ok';" },
    { name: "declaration file", filename: "types/component.d.ts", code: "import type { FC } from 'react'; export declare const Button: FC;" },
  ],
  invalid: [
    {
      name: "inline React FC type inside a component map",
      code: "type ComponentMap = Record<string, import('react').FC<{ label: string }>>;",
      output: null,
      errors: flagged,
    },
    {
      name: "inline React FunctionComponent type",
      code: "const Badge: import('react').FunctionComponent = () => <span />;",
      output: null,
      errors: flagged,
    },
    {
      name: "inline legacy React alias",
      code: "type Badge = import('react').VoidFunctionComponent<{ label: string }>;",
      output: null,
      errors: flagged,
    },
    {
      name: "react import is still visible where a shadow is out of scope",
      code: "import type { FC as Component } from 'react'; function identity<Component>(value: Component): Component { return value; } type Badge = Component;",
      output: null,
      errors: flagged,
    },
    {
      name: "react type import shares its name with a value declaration",
      code: "import type { FC } from 'react'; const FC = 0; type Badge = FC;",
      output: null,
      errors: flagged,
    },
  ],
});

it("declares safe autofix policy and executes the documented examples", async () => {
  expect(RULES["no-react-fc"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-react-fc"])).resolves.toBeGreaterThan(0);
});
