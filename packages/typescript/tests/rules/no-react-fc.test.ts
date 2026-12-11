import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-react-fc.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const JSX = { parserOptions: { lang: "tsx" as const } };
const flagged = [{ messageId: "noReactFc" }];

ruleTester({ lang: "tsx" }).run("no-react-fc", rule, {
  valid: [
    { name: "typed function component", languageOptions: JSX, code: "function Badge({ label }: { label: string }) { return <span>{label}</span>; }" },
    { name: "typed arrow component", languageOptions: JSX, code: "const Badge = ({ label }: { label: string }) => <span>{label}</span>;" },
    { name: "local FC type alias", code: "type FC = { id: string }; const item: FC = { id: '1' };" },
    { name: "FC imported from non-react module", code: "import type { FC } from './types'; const item: FC = {};" },
    { name: "shadowed React namespace", code: "namespace React { export type FC = string; } const value: React.FC = 'ok';" },
    { name: "declaration file", filename: "types/component.d.ts", code: "import type { FC } from 'react'; export declare const Button: FC;" },
  ],
  invalid: [
    { name: "named FC type import", languageOptions: JSX, code: "import type { FC } from 'react'; const Badge: FC<{ label: string }> = ({ label }) => <span>{label}</span>;", errors: flagged },
    { name: "named FunctionComponent import", languageOptions: JSX, code: "import { FunctionComponent } from 'react'; const Badge: FunctionComponent = () => <span />;", errors: flagged },
    { name: "aliased FC import", languageOptions: JSX, code: "import type { FC as Component } from 'react'; const Badge: Component = () => <span />;", errors: flagged },
    { name: "default React.FC", languageOptions: JSX, code: "import React from 'react'; const Badge: React.FC = () => <span />;", errors: flagged },
    { name: "namespace React.FunctionComponent", languageOptions: JSX, code: "import * as R from 'react'; const Badge: R.FunctionComponent = () => <span />;", errors: flagged },
    { name: "global React.FC", languageOptions: JSX, code: "const Badge: React.FC<{ label: string }> = ({ label }) => <span>{label}</span>;", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-react-fc"])).resolves.toBeGreaterThan(0);
});
