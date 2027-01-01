// vitest: shared-module-graph
import rule from "../../src/rules/require-button-accessible-name.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester({ lang: "tsx" });

const OPTIONS = [
  {
    components: [{ module: "@design/actions", export: "Button" }],
    iconModules: ["@design/icons"],
  },
] as const;

RULE_TESTER.run("require-button-accessible-name", rule, {
  valid: [
    { name: "a named motion button", code: '<><motion.button aria-label="Close"><svg /></motion.button><motion.button>Save</motion.button></>' },
    { name: "text in a motion element names the button", code: "<button><motion.span>Save</motion.span></button>" },
    { name: "a button of another library is not assumed to be native", code: "<Primitive.button><svg /></Primitive.button>" },
    "<Trigger render={<button />}>Open</Trigger>",
    "<Trigger render={ready ? <button /> : <span />}>Open</Trigger>",
    '<button children="Save" />',
    "<div hidden><button /></div>",
    "<button><span hidden hidden={false}>Save</span></button>",
    {
      code: 'import { Button } from "@design/actions"; const node = <Button render={<a href="/">Home</a>} />;',
      options: OPTIONS,
    },
    "<button>Save</button>",
    '<button aria-label="Close"><svg /></button>',
    '<button aria-labelledby="close-label"><svg /></button>',
    '<button title="Close"><svg /></button>',
    '<button><span className="sr-only">Close</span><svg aria-hidden="true" /></button>',
    '<button><img alt="Close" /></button>',
    "<button>{label}</button>",
    "<button aria-label={label}><svg /></button>",
    "<button {...props}><svg /></button>",
    "<button><ActionContent /></button>",
    '<Button aria-label="Close"><svg /></Button>',
    "<Button>Save</Button>",
    "<button><svg><title>Close</title></svg></button>",
    "<button hidden><svg /></button>",
    "<button aria-hidden={true}><svg /></button>",
    { name: "a bare aria-hidden hides the button and its descendants", code: "<><button aria-hidden><svg /></button><div aria-hidden><button /></div></>" },
    "<button hidden={true}><svg /></button>",
    { name: "preserves shadowed undefined and unknown hidden values", code: "function render(undefined, visible) { return <><button hidden={undefined} /><button hidden={visible} /></>; }" },
    { name: "preserves nonliteral void evaluation and forwarded props", code: "<><button hidden={void effect()} /><button hidden={undefined} {...props} /></>" },
    { name: "visible undefined children still provide the button name", code: "<button><span hidden={undefined}>Save</span><span hidden={void 0}>now</span></button>" },
    {
      code: 'import { Button as Action } from "@design/actions"; function render(Action) { return <Action><svg /></Action>; }',
      options: OPTIONS,
    },
    {
      code: 'import { Button as Action } from "another-library"; const action = <Action><svg /></Action>;',
      options: OPTIONS,
    },
    { code: "<button><svg /></button>", filename: "/repo/src/action.test.tsx" },
    {
      code: "<button><svg /></button>",
      filename: "/repo/src/fixtures/action.tsx",
    },
    { code: "// @generated\n<button><svg /></button>" },
    { name: "a dynamic label names conditional icons", code: 'import { Check, Copy } from "lucide-react"; const action = <Button aria-label={copied ? "Copied" : "Copy"}>{copied ? <Check /> : <Copy />}</Button>;' },
    { name: "a title names conditional icons", code: 'import { Check, Copy } from "lucide-react"; const action = <button title="Copy">{copied ? <Check /> : <Copy />}</button>;' },
    { name: "visually hidden text names conditional icons", code: 'import { Check, Copy } from "lucide-react"; const action = <button>{copied ? <Check /> : <Copy />}<span className="sr-only">Copy</span></button>;' },
    { name: "action text beside a pending icon", code: 'import { Send } from "lucide-react"; import { Spinner } from "./spinner"; const action = <Button disabled={sending}>{sending ? <Spinner aria-hidden /> : <Send />}{sending ? text.sending : text.send}</Button>;' },
    { name: "a glyph in each branch names the button", code: '<button>{open ? "×" : "+"}</button>' },
    { name: "one named branch is not provably empty", code: 'import { Copy } from "lucide-react"; const action = <button>{copied ? "Copied" : <Copy />}</button>;' },
    { name: "an unresolved branch component may supply a name", code: 'import { Check } from "lucide-react"; const action = <button>{copied ? <Check /> : <CopyLabel />}</button>;' },
    { name: "a shadowed icon import may supply a name", code: 'import { Check, Copy } from "lucide-react"; function render(Copy) { return <button>{copied ? <Check /> : <Copy />}</button>; }' },
    { name: "spread props may supply a name", code: 'import { Check, Copy } from "lucide-react"; const action = <button {...props}>{copied ? <Check /> : <Copy />}</button>;' },
    { name: "a delegated render owns the name", code: 'import { Check, Copy } from "lucide-react"; const action = <Button render={<a href="/copy" />}>{copied ? <Check /> : <Copy />}</Button>;' },
  ],
  invalid: [
    { name: "an icon in a motion button", code: 'import { X } from "lucide-react"; const close = <motion.button whileTap={{ scale: 0.9 }} onClick={onClose}><X /></motion.button>;', errors: [{ messageId: "missingName" }] },
    { name: "a switch whose knob is a motion element", code: "<m.button onClick={onToggle}><m.div animate={{ x: on ? 18 : 2 }} /></m.button>", errors: [{ messageId: "missingName" }] },
    {
      name: "reports conditional icons in either branch order",
      code: 'import { Check, Copy } from "lucide-react"; const actions = <><button>{copied ? <Check /> : <Copy />}</button><Button>{(copied ? <Copy /> : <Check />) as ReactNode}</Button></>;',
      errors: [{ messageId: "missingName" }, { messageId: "missingName" }],
    },
    {
      name: "disabled controls still need a name",
      code: 'import { Check, Copy } from "lucide-react"; const actions = <><Button disabled>{copied ? <Check /> : <Copy />}</Button><button aria-disabled="true">{copied ? <Check /> : busy ? <Copy /> : null}</button></>;',
      errors: [{ messageId: "missingName" }, { messageId: "missingName" }],
    },
    {
      name: "reports configured buttons with aliased and namespace icons",
      code: 'import { Button as Action } from "@design/actions"; import * as Icons from "@design/icons"; import { Close as X } from "@design/icons"; const action = <Action>{open ? <Icons.Open /> : <X />}</Action>;',
      options: OPTIONS,
      errors: [{ messageId: "missingName" }],
    },
    {
      name: "reports a button suppressed by a disable comment (Oxlint's RuleTester ignores disable directives)",
      code: "// eslint-disable-next-line @rule-tester/require-button-accessible-name -- demonstrated external labeling\n<button><svg /></button>",
      errors: [{ messageId: "missingName" }],
    },
    { name: "reports an unnamed button with global undefined or void zero hidden props", code: "<><button hidden={undefined} /><button hidden={void 0} /></>", errors: [{ messageId: "missingName" }, { messageId: "missingName" }] },
    { name: "global undefined and void zero do not hide unnamed descendants", code: "<><div hidden={undefined}><button /></div><div hidden={void 0}><button /></div></>", errors: [{ messageId: "missingName" }, { messageId: "missingName" }] },
    { name: "local undefined keeps child and ancestor hidden behavior", code: "function render() { const undefined = true; return <><div hidden={undefined}><button /></div><button><span hidden={undefined}>Save</span></button></>; }", errors: [{ messageId: "missingName" }] },
    { name: "text under a bare aria-hidden names nothing", code: "<button><span aria-hidden>Close</span></button>", errors: [{ messageId: "missingName" }] },
    { name: "aria-hidden set to false hides nothing", code: "<div aria-hidden={false}><button /></div>", errors: [{ messageId: "missingName" }] },
    { code: "<Button />", errors: [{ messageId: "missingName" }] },
    {
      code: "<Button><svg /></Button>",
      errors: [{ messageId: "missingName" }],
    },
    {
      code: 'import { X } from "lucide-react"; const action = <Button><X /></Button>;',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: 'import { X } from "lucide-react"; const action = <button><X /></button>;',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: '<button><svg aria-hidden="true" /></button>',
      errors: [{ messageId: "missingName" }],
    },
    { code: "<button />", errors: [{ messageId: "missingName" }] },
    {
      code: '<button aria-label=" "><svg /></button>',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: '<button aria-label={""}><svg /></button>',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: '<button><span aria-hidden="true">Close</span><svg /></button>',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: '<button>{null}{false}{""}<svg /></button>',
      errors: [{ messageId: "missingName" }],
    },
    {
      code: 'import { Button as Action } from "@design/actions"; import { Close } from "@design/icons"; const action = <Action><Close /></Action>;',
      options: OPTIONS,
      errors: [{ messageId: "missingName" }],
    },
    {
      code: 'import * as Actions from "@design/actions"; const action = <Actions.Button><svg /></Actions.Button>;',
      options: OPTIONS,
      errors: [{ messageId: "missingName" }],
    },
    {
      code: 'import Action from "@design/actions"; const action = <Action><svg /></Action>;',
      options: [
        { components: [{ module: "@design/actions", export: "default" }] },
      ],
      errors: [{ messageId: "missingName" }],
    },
  ],
});
