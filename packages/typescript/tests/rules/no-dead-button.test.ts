import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-dead-button.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "deadButton" }];

function panel(body: string): string {
  return `export function Panel({ onSave, submit, kind, children, ref }) { return <div>${body}</div>; }`;
}

function reported(name: string, cases: readonly string[]) {
  return cases.map((body, index) => ({ name: `${name} (${index + 1})`, code: panel(body), errors: ERRORS }));
}

function silent(name: string, cases: readonly string[]) {
  return cases.map((body, index) => ({ name: `${name} (${index + 1})`, code: panel(body) }));
}

ruleTester({ lang: "tsx" }).run("no-dead-button", rule, {
  valid: [
    { name: "button with click handler", code: panel(`<button type="button" onClick={onSave}>Save</button>`) },
    ...silent("has its own purpose", [
      `<button type="submit">Save</button>`,
      `<button type="reset">Reset</button>`,
      `<button type={submit ? "submit" : "button"}>Save</button>`,
      `<button type={kind}>Save</button>`,
      `<button type="button" disabled>Soon</button>`,
      `<button type="button" aria-hidden="true">Decor</button>`,
      `<button type="button" hidden>Hidden</button>`,
      `<button type="button" ref={ref}>Attach</button>`,
      `<button type="button" popoverTarget="menu">Open</button>`,
      `<button type="button" popovertarget="menu">Open</button>`,
      `<button type="button" commandFor="dlg" command="show-modal">Open</button>`,
      `<button type="button" commandfor="dlg" command="show-modal">Open</button>`,
      `<button type="button" {...props}>Spread</button>`,
      `<button type="button" data-action="copy">Copy</button>`,
      `<motion.button onTap={onSave} whileHover={{ scale: 1.05 }}>Go</motion.button>`,
    ]),
    ...silent("something around it acts", [
      `<form onSubmit={onSave}><button>Submit</button></form>`,
      `<a href="/go"><button type="button">Go</button></a>`,
      `<div onClick={onSave}><button type="button">Row</button></div>`,
      `<div inert><button type="button">Mock</button></div>`,
      `<TooltipTrigger asChild><button type="button">Info</button></TooltipTrigger>`,
      `<DialogClose><div className="p-2"><button type="button">Close</button></div></DialogClose>`,
      `<NavLink to="/home"><span>Home</span><button type="button">Home</button></NavLink>`,
      `<Popover.Trigger render={<button type="button">Open</button>} />`,
      `<Menu trigger={submit ? <button type="button">Open</button> : null} />`,
      `<PermissionGate><button type="button">Allow</button></PermissionGate>`,
      `<div className="group"><button type="button">Hover</button><span className="hidden group-hover:block">Tip</span></div>`,
      `<div className="group"><span>CVV</span><button type="button" aria-describedby="cvv-tip">?</button><span className="hidden group-hover:block group-focus-within:block" id="cvv-tip" role="tooltip">3-digit</span></div>`,
      `<button type="button" className="group relative">?<span className="hidden group-hover:block">Tip</span></button>`,
      `<div className="relative"><button type="button" className="peer">?</button><span className="hidden peer-hover:block">Tip</span></div>`,
      `<Draggable handle=".drag-grip"><button type="button" className="drag-grip">Move</button></Draggable>`,
      `<motion.div {...getRootProps()} whileHover={{ scale: 1.01 }}><button type="button">Choose file</button></motion.div>`,
    ]),
    {
      name: "document click listener matching button class",
      code: `import { useEffect } from "react";
        export function Stage() {
          useEffect(() => {
            const onClick = (e) => { if (e.target.closest(".call-btn")) console.log("hit"); };
            document.addEventListener("click", onClick);
            return () => document.removeEventListener("click", onClick);
          }, []);
          return <section><button type="button" className="call-btn">Call</button></section>;
        }`,
    },
    {
      name: "ancestor ref click listener",
      code: `import { useEffect, useRef } from "react";
        export function Strip() {
          const box = useRef(null);
          useEffect(() => { box.current?.addEventListener("click", () => {}); }, []);
          return <div ref={box}><button type="button">One</button></div>;
        }`,
    },
    {
      name: "local component clones child with onClick",
      code: `import { cloneElement } from "react";
        function Clickable({ children, onHit }) { return cloneElement(children, { onClick: onHit }); }
        export function Page({ onHit }) { return <section><Clickable onHit={onHit}><button type="button">Go</button></Clickable></section>; }`,
    },
    {
      name: "local component delegates click on wrapper",
      code: `function Toolbar({ children, onPick }) { return <div onClick={onPick}>{children}</div>; }
        export function Page({ onPick }) { return <Toolbar onPick={onPick}><button type="button">Bold</button></Toolbar>; }`,
    },
    {
      name: "local mock frame sets inert",
      code: `function PhoneFrame({ children }) { return <div inert>{children}</div>; }
        export function Page() { return <PhoneFrame><button type="button">Send</button></PhoneFrame>; }`,
    },
    {
      name: "local wrapper guards missing handler with disabled",
      code: `function Tile({ label, onClick }) { return <button type="button" disabled={!onClick} onClick={onClick}>{label}</button>; }
        export function Page() { return <div><Tile label="Soon" /></div>; }`,
    },
    {
      name: "local wrapper conditionally renders button",
      code: `function Record({ copy, label, onCopy }) { return <div>{copy ? <button type="button" onClick={onCopy}>Copy</button> : null}<span>{label}</span></div>; }
        export function Profile({ onCopy }) { return <div><Record label="Name" /><Record copy label="IBAN" onCopy={onCopy} /></div>; }`,
    },
    {
      name: "local wrapper uses nested destructuring for handler",
      code: `function ActionCard({ title, action: { onClick } }) { return <div><h3>{title}</h3><button type="button" onClick={onClick}>Go</button></div>; }
        export function Page({ go }) { return <div><ActionCard title="A" action={{ onClick: go }} /></div>; }`,
    },
    {
      name: "local wrapper has early-return guard before button",
      code: `function ActionRow({ label, editable, onEdit }) { if (!editable) return <div>{label}</div>; return <div><span>{label}</span><button type="button" onClick={onEdit}>Edit</button></div>; }
        export function Page({ edit }) { return <section><ActionRow label="Read-only" /><ActionRow label="Editable" editable onEdit={edit} /></section>; }`,
    },
    {
      name: "local wrapper forwards rest props and caller passes onClick",
      code: `function LocalRow({ label, ...props }) { return <div {...props}><span>{label}</span><button type="button">Go</button></div>; }
        export function Page({ onGo }) { return <div><LocalRow label="A" onClick={onGo} /></div>; }`,
    },
    {
      name: "anonymous default export forwards rest props on wrapper",
      code: `export default function ({ label, ...props }) { return <div {...props}><span>{label}</span><button type="button">Open</button></div>; }`,
    },
    {
      name: "exported component forwards own rest props on wrapper",
      code: `export function TriggerBox({ label, ...props }) { return <div {...props}><span>{label}</span><button type="button">Open</button></div>; }`,
    },
    {
      name: "untyped button in fragment inside parent form",
      code: `function Fields() { return <><input name="x" /><button>Save</button></>; }
        export function Page({ save }) { return <form onSubmit={save}><Fields /></form>; }`,
    },
    {
      name: "button stored in variable and passed to render prop",
      code: `export function Page() { const trigger = <button type="button">Menu</button>; return <MenuTrigger render={trigger} />; }`,
    },
    {
      name: "span role=button passed via render prop",
      code: `export function Status({ text }) { return <InfoTip content={text} render={<span role="button" tabIndex={0}>Status</span>} />; }`,
    },
    {
      name: "exported single-button component",
      code: `export function IconButton({ label }) { return <button type="button">{label}</button>; }`,
    },
    {
      name: "email template excluded",
      code: `import { Html } from "@react-email/components"; export function Mail() { return <Html><button type="button">Open</button></Html>; }`,
    },
    {
      name: "test file excluded",
      code: panel(`<button type="button">Dead</button>`),
      filename: "src/panel.test.tsx",
    },
  ],
  invalid: [
    { name: "plain dead button", code: panel(`<button type="button" className="btn">Share</button>`), errors: ERRORS },
    ...reported("dead native and animated buttons", [
      `<button>Save</button>`,
      `<button type="button" aria-label="Close">X</button>`,
      `<button type="button" popoverTargetAction="toggle">Menu</button>`,
      `<button type="button" command="show-modal">Open</button>`,
      `<button type="button" onClick={() => {}}>Noop</button>`,
      `<button type="button" onClick={() => { /* TODO */ }}>Comment noop</button>`,
      `<button type="button" onClick={(e: React.MouseEvent) => {}}>Typed noop</button>`,
      `<button type="button" onClick={e => { return; }}>Return noop</button>`,
      `<button type="button" onClick={function () {}}>Func noop</button>`,
      `<button type="button" onClick={() => void 0}>Void noop</button>`,
      `<button type="button" onClick={undefined}>Undef</button>`,
      `<button type="button" onClick={null}>Null</button>`,
      `<button type="button" disabled={false}>Not disabled</button>`,
      `<button type="button" aria-disabled="false">Not aria-disabled</button>`,
      `<button type="button" aria-hidden="false">Visible</button>`,
      `<button type="button" inert={false}>Not inert</button>`,
      `<motion.button whileHover={{ scale: 1.05 }} whileTap={{ scale: 0.95 }}>Attach</motion.button>`,
      `<span role="button" tabIndex={0}>Share</span>`,
      `<div role={"button"} tabIndex={0}>Expr role</div>`,
      `<form onSubmit={onSave}><input /><button type="button">Attach</button></form>`,
      `<TooltipProvider><div><button type="button">Dead</button></div></TooltipProvider>`,
      `<Dialog open={submit} onOpenChange={onSave}><DialogContent><button type="button">Dead Save</button></DialogContent></Dialog>`,
      `<ButtonGroup><button type="button">A</button></ButtonGroup>`,
      `<div className="group"><span className="opacity-0 group-hover:opacity-100">Glow</span><p>Body</p><button type="button">Dead</button></div>`,
      `<Card><button type="button">Inside card</button></Card>`,
      `<AnimatePresence><button type="button">Fade</button></AnimatePresence>`,
    ]),
    {
      name: "local wrapper called without its optional handler",
      code: `function Tile({ label, onClick }) { return <button type="button" onClick={onClick}>{label}</button>; }
        export function Page({ open }) { return <div><Tile label="A" onClick={open} /><Tile label="B" /></div>; }`,
      errors: ERRORS,
    },
    {
      name: "local wrapper called with empty handler",
      code: `function Tile({ label, onClick }) { return <button type="button" onClick={onClick}>{label}</button>; }
        export function Page({ open }) { return <div><Tile label="A" onClick={open} /><Tile label="B" onClick={() => {}} /></div>; }`,
      errors: ERRORS,
    },
    {
      name: "i18n key string does not poison class selector check",
      code: `export function Card({ t }) { return <div><h2>{t("nav.flex")}</h2><button type="button" className="flex items-center">Dead</button></div>; }`,
      errors: ERRORS,
    },
    {
      name: "local pass-through wrapper around dead button",
      code: `function Shell({ children }) { return <div className="box">{children}</div>; }
        export function Page() { return <Shell><button type="button">Tap</button></Shell>; }`,
      errors: ERRORS,
    },
    {
      name: "local component clones only aria-describedby",
      code: `import { cloneElement } from "react";
        function Hint({ children }) { return cloneElement(children, { "aria-describedby": "tip" }); }
        export function Page() { return <div><Hint><button type="button">Info</button></Hint></div>; }`,
      errors: ERRORS,
    },
    {
      name: "motion button beside uncontrolled input without form",
      code: `import { motion } from "motion/react";
        export function Composer({ attach }) {
          return <div><motion.button aria-label="Attach" whileHover={{ scale: 1.05 }} whileTap={{ scale: 0.95 }}>+</motion.button><input aria-label="Message" onFocus={attach} /></div>;
        }`,
      errors: ERRORS,
    },
    {
      name: "document click listener targets a different class",
      code: `import { useEffect } from "react";
        export function Stage() {
          useEffect(() => {
            const onClick = (e) => { if (e.target.closest(".other-btn")) console.log("hit"); };
            document.addEventListener("click", onClick);
            return () => document.removeEventListener("click", onClick);
          }, []);
          return <section><button type="button" className="call-btn">Call</button></section>;
        }`,
      errors: ERRORS,
    },
    {
      name: "ancestor ref listens only for scroll",
      code: `import { useEffect, useRef } from "react";
        export function Strip() {
          const box = useRef(null);
          useEffect(() => { box.current?.addEventListener("scroll", () => {}); }, []);
          return <div ref={box}><button type="button">One</button></div>;
        }`,
      errors: ERRORS,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-dead-button"])).resolves.toBe(2);
});
