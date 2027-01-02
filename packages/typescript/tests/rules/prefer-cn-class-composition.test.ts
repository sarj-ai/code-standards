import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-cn-class-composition.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const IMPORTS = 'import { cn } from "./cn"; import S from "./a.module.css"; import T from "./text-field.module.css"; import N from "./text.module.css"; import I from "./text-field/index.module.css"; ';

ruleTester().run("prefer-cn-class-composition", rule, {
  valid: [
    { filename: "src/a.tsx", code: "const el = <span className={cn('size-4', busy && 'animate-spin')} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`bg-${tone}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`p-2 text-${size}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`size-4`} />;" },
    { filename: "src/a.tsx", code: "const el = <a href={`#check-${id}`} title={'a ' + b} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={'grid-cols-' + n} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={'p-2 ' + 'm-2'} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={busy ? 'animate-spin' : 'opacity-50'} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={busy ? `bg-${tone}` : 'opacity-50'} />;" },
    { filename: "src/a.tsx", code: "const cls = cn(active ? 'bg-primary' : 'bg-muted');" },
    { filename: "src/a.tsx", code: "const cls = cn((ok ? '' : ' ') || 'fallback');" },
    { filename: "src/a.tsx", code: "const el = <span className={`bg-${tone} ${flag && ' '}${ok ? 'x y' : 'y x'}`} />;" },
    { filename: "src/a.tsx", code: "const cls = cn(active ? 'p-2 p-4' : 'p-4 p-2');" },
    { filename: "src/a.tsx", code: "const cls = cn(['base', active ? 'px-2 p-4' : 'p-4 px-2']);" },
    { filename: "src/a.tsx", code: "const cls = twMerge(active ? 'flex hidden' : 'hidden flex');" },
    { filename: "src/a.tsx", code: "const cls = cn(active ? 'p-2 p-4 p-2' : 'p-2 p-4');" },
    { filename: "src/a.tsx", code: "const cls = twMerge(clsx(active ? 'p-2 p-4' : 'p-4 p-2'));" },
    { filename: "src/a.tsx", code: "const cls = cn(active ? 'p-2 p-4 sr-only' : 'p-4 p-2 sr-only', 'not-sr-only');" },
    { filename: "src/a.tsx", code: "const cls = cn([active ? 'p-2 p-4 sr-only' : 'p-4 p-2 sr-only', extra]);" },
    { filename: "src/a.tsx", code: "const el = <div className={`bg-${tone} ${ok ? 'flex p-2' : 'p-2 flex'}${on ? ' active' : ''}${other}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`foo${on ? ' ' : ''}bar`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`prefix${on ? 'abc abc' : 'abc'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`${on ? 'abc abc' : 'abc'}suffix`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`btn${on ? ' on' : 'on'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`${base}\\u00a0${suffix}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={on ? 'a\\u00a0b' : 'a b'} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={['a', 'b'].join('-')} />;" },
    { filename: "src/a.tsx", code: "const el = (Boolean) => <div className={['a', 'b'].filter(Boolean).join(' ')} />;" },
    { filename: "src/a.tsx", code: "const label = active ? '' : '';" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${prefix}${suffix}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${size}${on ? ' on' : '-off'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${size}${on ? ' on ' : ''}${unit}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${size}${on ? ` ${x}` : ''}${unit}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${size}${on ? `${x} b` : ''}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`flex ${size}${on ? '' + x : ''}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={`text-${'sm'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <span className={'flex ' + prefix + suffix} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={on ? 'flex items-center gap-2 p-4 bg-primary' : 'flex items-center gap-2 p-4 bg-muted'} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={on ? 'flex flex items-center items-center gap-2 bg-primary' : 'flex items-center gap-2 bg-muted'} />;" },
    { filename: "src/a.tsx", code: "const el = <div title={on ? 'a b c d e x' : 'a b c d e y'} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={on ? 'a b c d e x' : other} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={`prefix${on ? 'a b c d e x' : 'a b c d e y'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={`btn-${on ? 'primary flex items-center gap-2 rounded border' : 'primary flex items-center gap-2 rounded shadow'}`} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={`${on ? 'a b c d e x' : 'a b c d e y'}suffix`} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={`prefix${flag && (on ? 'a b c d e x' : 'a b c d e y')}`} />;" },
    { filename: "src/a.tsx", code: "const cls = cn(on ? 'flex items-center gap-2 p-2 p-4' : 'flex items-center gap-2 p-4 p-2');" },
    { filename: "src/a.tsx", code: "const cls = cn(on ? 'flex items-center gap-2 p-2 p-4 bg-primary' : 'flex items-center gap-2 p-4 p-2 bg-muted');" },
    { filename: "src/a.tsx", code: "function cx(msg: string) { return msg.toUpperCase(); } const out = cx(kind === 'chat' ? 'The chat is still running and waiting' : 'The call is still running and waiting');" },
    { filename: "src/a.tsx", code: "const cn = (msg: string) => msg; const out = cn(ok ? 'The chat is still running and waiting' : 'The call is still running and waiting');" },
    { filename: "src/a.tsx", code: "import { format as cx } from './text'; const out = cx(ok ? 'The chat is still running and waiting' : 'The call is still running and waiting');" },
    { filename: "src/a.tsx", code: "import cn from './country'; const out = cn(ok ? 'The chat is still running and waiting' : 'The call is still running and waiting');" },
    { filename: "src/a.tsx", code: "import { cn } from './cn'; function Box({ dense }: { dense: boolean }) { const cls = dense ? 'flex items-center gap-2 p-2 p-4 bg-primary' : 'flex items-center gap-2 p-4 p-2 bg-muted'; return <div className={cn(cls)} />; }" },
    { filename: "src/a.tsx", code: "const cls = on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'; const el = <div className={cls} title={cls} />;" },
    { filename: "src/a.tsx", code: "export const cls = on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "let cls = on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={on ? 'a\\u00a0b c d e f x' : 'a b c d e f y'} />;" },
    { filename: "src/a.tsx", code: "const el = <div className={a ? 'flex items-center gap-2 p-4 border bg-red-500' : b ? 'flex items-center gap-2 p-4 border bg-blue-500' : 'hidden'} />;" },
    { filename: "src/a.tsx", code: "const cls = `lever-${id}`; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "export const cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "const cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; export { cls }; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "let cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; const el = <div className={cls} />;" },
    { filename: "src/a.tsx", code: "const cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; const el = <div className={cls} title={cls} />;" },
    { filename: "src/a.tsx", code: "function F() { const cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; console.log(cls); return <div className={cls} />; }" },
    { filename: "src/a.tsx", code: "function F() { const a: string = b; const b: string = a; return <div className={a} />; }" },
    { filename: "src/a.tsx", code: "const cls = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; const el = <div className={cls || 'p-2'} />;" },
    { filename: "src/a.tsx", code: "import { cn } from '@/lib/utils'; function Box({ on }: { on: boolean }) { const cn = (value: string) => value.toUpperCase(); const cls = `p-4 ${on ? 'flex' : ''}`; return <div className={cn(cls)} />; }" },
    { filename: "src/a.tsx", code: "import classNames from 'classnames/bind'; const cx = classNames.bind({}); function Box({ on }: { on: boolean }) { const cls = `p-4 ${on ? 'flex' : 'block'}`; return <div className={cx(cls)} />; }" },
    { filename: "src/a.test.tsx", code: "const el = <span className={`size-4 ${x}`} />;" },
    { filename: "src/a.test.tsx", code: "const el = <div className={on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'} />;" },
  ],
  invalid: [
    {
      filename: "src/a.tsx",
      code: "const el = <span className={`size-3 ${busy ? 'animate-spin' : ''}`} />;",
      errors: [{ messageId: "templateClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`${ROW} border-b p-2`} />;",
      errors: [{ messageId: "templateClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <Icon iconClassName={`size-4 ${tone}`} />;",
      errors: [{ messageId: "templateClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={'flex gap-2 ' + extra} />;",
      errors: [{ messageId: "concatClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`text-2xl ${alert ? '' : ''}`} />;",
      errors: [{ messageId: "templateClassName" }, { messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={on ? `${styles.card} ${styles.on}` : styles.card} />;",
      errors: [{ messageId: "templateClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={extra && (on ? 'p-2 ' + extra : ['m-2', extra].join(' '))} />;",
      errors: [{ messageId: "concatClassName" }, { messageId: "concatClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = cn('text-2xl', ok ? 'font-bold  p-2' : 'font-bold p-2');",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={ok ? 'p-2' : 'p-2'} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = twMerge(ok ? 'flex p-2' : 'p-2 flex');",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = clsx(ok ? 'flex hidden' : 'hidden flex');",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    ...[
      "const cls = cn(ok ? 'p-2 flex p-4' : 'flex p-2 p-4');",
      "const cls = twMerge(ok ? 'p-2 p-4 p-4' : 'p-2 p-4');",
      "const cls = cn(ok ? 'p-2 p-4' : 'p-4 p-2', 'p-0');",
      "const cls = twMerge(ok ? 'p-2 p-4' : 'p-4 p-2', ['p-0']);",
      "const cls = cn(ok ? 'p-2 p-4' : 'p-4 p-2', [false, ['p-0']]);",
      "const cls = cn(ok ? 'p-2 p-4 p-4' : 'p-2 p-4', extra);",
      "const cls = cn((ok ? '' : ' ') ?? 'fallback');",
      "const el = <div className={`bg-${tone} ${ok ? 'flex p-2' : 'p-2 flex'}${on ? ' active' : ''}`} />;",
      "const el = <div className={`bg-${tone} ${on ? 'active ' : ''}${ok ? 'flex p-2' : 'p-2 flex'}`} />;",
    ].map((code) => ({ filename: "src/a.tsx", code, errors: [{ messageId: "identicalClassTernary" }] })),
    {
      filename: "src/a.tsx",
      code: "const cls = cn(ok ? 'p-2\\u00a0flex' : 'p-2 flex');",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`bg-${tone} ${ok ? 'foo bar ' : 'bar foo '}${suffix}`} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`bg-${ok ? 'red' : 'red'}`} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`bg-${color} ${ok ? 'flex p-2' : 'p-2 flex'}`} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={['flex gap-2', active && 'bg-primary'].filter(Boolean).join(' ')} />;",
      errors: [{ messageId: "concatClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "type Boolean = string; const el = <div className={['flex', extra].filter(Boolean).join(' ')} />;",
      errors: [{ messageId: "concatClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={['flex', extra].join(' ')} />;",
      errors: [{ messageId: "concatClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = cn(['flex', ok ? 'p-2 text-sm' : 'text-sm p-2']);",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = cn(primary ? 'bg-primary' : secondary ? 'bg-muted' : 'bg-muted');",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'} />;",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <Icon iconClassName={on ? 'flex items-center gap-2 rounded border text-primary' : 'flex items-center gap-2 rounded border text-muted'} />;",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={on ? 'flex items-center gap-2 rounded border p-4' : 'flex items-center gap-2 rounded border p-4'} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={`bg-${tone} ${on ? 'flex items-center gap-2 rounded border text-sm' : 'flex items-center gap-2 rounded border text-xs'}`} />;",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = clsx(on ? 'flex items-center gap-2 rounded border text-sm' : 'flex items-center gap-2 rounded border text-xs');",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = twMerge(on ? 'flex items-center gap-2 rounded border text-sm' : 'flex items-center gap-2 rounded border text-xs');",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={[on ? 'flex items-center gap-2 rounded border text-sm' : 'flex items-center gap-2 rounded border text-xs', extra].join(' ')} />;",
      errors: [{ messageId: "concatClassName" }, { messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const cls = cn(on ? 'flex items-center gap-2 rounded border p-2 p-4' : 'flex items-center gap-2 rounded border p-4 p-2');",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={a ? 'flex items-center gap-2 rounded border' : b ? 'flex items-center gap-2 rounded border' : 'flex items-center gap-2 rounded border'} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={on ? 'flex items-center ' + 'gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'} />;",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "const el = <div className={on ? 'flex items-center ' + 'gap-2 rounded border' : 'flex items-center gap-2 rounded border'} />;",
      errors: [{ messageId: "identicalClassTernary" }],
    },
    {
      filename: "src/a.tsx",
      code: "import clsx from 'clsx'; const out = clsx(on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted');",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function TypeIcon({ crit }: { crit: boolean }) { const cls = `w-4 h-4 shrink-0 ${crit ? 'text-red-500' : 'text-blue-500'}`; return <><div className={cls} /><span className={cls} /></>; }",
      errors: [{ messageId: "templateClassName", data: { attribute: "className" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function Badge({ extra }: { extra: string }) { const cls = 'flex gap-2 ' + extra; return <Icon iconClassName={cls} />; }",
      errors: [{ messageId: "concatClassName", data: { attribute: "iconClassName" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function Badge({ active }: { active: boolean }) { const cls = ['flex gap-2', active && 'bg-primary'].filter(Boolean).join(' '); return <div className={cls} />; }",
      errors: [{ messageId: "concatClassName", data: { attribute: "className" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function Box({ on, crit }: { on: boolean; crit: boolean }) { const base = `w-4 h-4 ${crit ? 'text-red-500' : 'text-blue-500'}`; const cls = base; return <div className={on ? cls : 'p-2'} />; }",
      errors: [{ messageId: "templateClassName", data: { attribute: "className" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function Box({ active, crit }: { active: boolean; crit: boolean }) { const cls = active ? `p-4 ${crit ? 'text-red-500' : 'text-blue-500'}` : 'p-2'; return <div className={cls} />; }",
      errors: [{ messageId: "templateClassName", data: { attribute: "className" } }],
    },
    {
      filename: "src/a.tsx",
      code: "function Row({ shaded }: { shaded: boolean }) { const look = `flex items-center ${shaded ? 'bg-muted' : ''}`; return <><div className={look} /><button className={`${look} w-full`} /></>; }",
      errors: [{ messageId: "templateClassName" }, { messageId: "templateClassName" }],
    },
    {
      filename: "src/a.tsx",
      code: "function Toggle({ on }: { on: boolean }) { const cls = on ? 'flex items-center gap-2 rounded border bg-primary' : 'flex items-center gap-2 rounded border bg-muted'; return <><button className={cls} /><span className={cls} /></>; }",
      errors: [{ messageId: "sharedClassTernary", data: { count: "5" } }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={\`\${S["card"]} \${S.row}  wide\`} />;`,
      output: `${IMPORTS}const el = <div className={cn(S["card"], S.row, "wide")} />;`,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={"wide " + S.card} />;`,
      output: `${IMPORTS}const el = <div className={cn("wide", S.card)} />;`,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={[S.card, n > 1 && S.row, n === 2 ? S.on : ""].filter(Boolean).join(" ")} />;`,
      output: `${IMPORTS}const el = <div className={cn(S.card, n > 1 && S.row, n === 2 && S.on)} />;`,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={[S.card, on ? S.on : ""].filter(Boolean).join(" ")} />;`,
      output: null,
      errors: [{
        messageId: "concatClassName",
        suggestions: [{ messageId: "composeWithCn", output: `${IMPORTS}const el = <div className={cn(S.card, on ? S.on : "")} />;` }],
      }],
    },
    ...[
      ["`p-4 ${on ? 'p-2' : ''}`", "cn(\"p-4\", on ? 'p-2' : '')"],
      ["`${S.card} p-4 p-2`", "cn(S.card, \"p-4 p-2\")"],
      ["`${S.card} ${className}`", "cn(S.card, className)"],
      ["`${S.card}${on ? ' p-2 m-2' : ''}${''}`", "cn(S.card, on ? ' p-2 m-2' : '')"],
      ["`${N.root} ${N.on}`", "cn(N.root, N.on)"],
      ["`${I.root} ${I.on}`", "cn(I.root, I.on)"],
      ["`${T.root} ${T.on}`", "cn(T.root, T.on)"],
      ["`${S.card} ${count && S.row}`", "cn(S.card, count && S.row)"],
      ["`${S.card} ${!busy && S.row}`", "cn(S.card, !busy && S.row)"],
      ["`${S.card} ${S[ok ? 'on' : '']}`", "cn(S.card, S[ok ? 'on' : ''])"],
      ["`${S.card} ${(log(), S.row)}`", "cn(S.card, (log(), S.row))"],
    ].map(([before, after]) => ({
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={${before}} />;`,
      output: null,
      errors: [
        {
          messageId: "templateClassName",
          suggestions: [{ messageId: "composeWithCn", output: `${IMPORTS}const el = <div className={${after}} />;` }],
        },
      ],
    })),
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={[S.card, n > 1 && S.row].join(" ")} />;`,
      output: null,
      errors: [{
        messageId: "concatClassName",
        suggestions: [{ messageId: "composeWithCn", output: `${IMPORTS}const el = <div className={cn(S.card, n > 1 && S.row)} />;` }],
      }],
    },
    {
      filename: "src/a.tsx",
      code: "import S from './a.module.css'; const el = <div className={`${S.card} ${S.row}`} />;",
      output: null,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={\`\${S.card} \${/* why */ S.row}\`} />;`,
      output: null,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={[S.card, ...extra].join(" ")} />;`,
      output: null,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      filename: "src/a.tsx",
      code: `${IMPORTS}const f = (cn) => <div className={\`\${S.card} \${S.row}\`} />;`,
      output: null,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    },
    ...[
      "`${base}${className ? ` ${className}` : ''}`",
      "`${base}${on ? ' active' : ''}${off ? ' disabled' : ''}`",
      "`flex ${size}${on ? ' active' : ''}${off ? ' disabled' : ''}`",
      "`card ${size}${className && ` ${className}`}`",
      "`${on ? 'active ' : ''}${off ? 'disabled ' : ''}${base}`",
      "`card${on ? ' active' : ''}`",
      "`${base}${className ? ' ' + className : ''}`",
      "`${on ? size + ' ' : ''}${base}`",
    ].map((value) => ({
      filename: "src/a.tsx",
      code: `const el = <div className={${value}} />;`,
      errors: [{ messageId: "templateClassName" }],
    })),
    ...[
      "`${ok ? S.a : ''} ${ok ? S.b : ''}` || S.b",
      "(flag ? `${ok ? S.a : ''} ${ok ? S.b : ''}` : S.c) && S.b",
    ].map((value) => ({
      filename: "src/a.tsx",
      code: `${IMPORTS}const el = <div className={${value}} />;`,
      output: null,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    })),
    ...[
      'import cn from "./a.module.css"; import S from "./a.module.css";',
      'import { format as cn } from "./format"; import S from "./a.module.css";',
      'import type { cn } from "./cn"; import S from "./a.module.css";',
      'import { type cn } from "./cn"; import S from "./a.module.css";',
    ].map((imports) => ({
      filename: "src/a.tsx",
      code: `${imports} const el = <div className={\`\${S.card} \${S.row}\`} />;`,
      output: null,
      errors: [{ messageId: "templateClassName", suggestions: [] }],
    })),
  ],
});

const MERGE_IMPORTS = 'import { clsx, type ClassValue } from "clsx";\nimport { twMerge } from "tailwind-merge";\n';
const PLAIN_HELPER = `${MERGE_IMPORTS}export const label = "x";\nexport function cn(...inputs: ClassValue[]): string {\n  return twMerge(clsx(inputs));\n}\n`;
const ALIASES = '{ "compilerOptions": { "paths": { "@/*": ["./*"] } } }';

function project(files: Readonly<Record<string, string>>): string {
  const root = mkdtempSync(join(tmpdir(), "cn-composition-"));
  for (const [path, source] of Object.entries({ "package.json": "{}", "tsconfig.json": ALIASES, ...files })) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), source);
  }
  return join(root, "components/panel.tsx");
}

const filename = project({ "lib/utils.ts": PLAIN_HELPER });
const SITE = "const el = <div className={`p-4 ${n > 1 ? 'flex' : ''}`} />;";
const FIXED_SITE = "const el = <div className={cn(\"p-4\", n > 1 && 'flex')} />;";
const CN_IMPORT = 'import { cn } from "@/lib/utils";\n';
const template = { messageId: "templateClassName" };
const unfixed = { ...template, suggestions: [] };
const sharedFive = { messageId: "sharedClassTernary", data: { count: "5" } };
const sharedSix = { messageId: "sharedClassTernary", data: { count: "6" } };
const SHARED_BASE = "flex items-center gap-2 rounded-md border";
const SHARED_LEFT = `${SHARED_BASE} bg-primary text-sm`;
const SHARED_RIGHT = `${SHARED_BASE} bg-muted text-xs`;

ruleTester({ lang: "tsx" }).run("prefer-cn-class-composition with a project helper", rule, withDefaults({ filename }, {
  valid: [{ name: "partial words are not reported", code: "const el = <div className={`p-2 text-${on ? 'sm' : 'lg'}`} />;" }],
  invalid: [
    { name: "first statement", code: SITE, output: `${CN_IMPORT}${FIXED_SITE}`, errors: [template] },
    { name: "already imported", code: `${CN_IMPORT}${SITE}`, output: `${CN_IMPORT}${FIXED_SITE}`, errors: [{ ...template, suggestions: [] }] },
    { name: "already imported by a relative path", code: `import { cn } from "../lib/utils";\n${SITE}`, output: `import { cn } from "../lib/utils";\n${FIXED_SITE}`, errors: [template] },
    {
      name: "several findings share one import",
      code: `${SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      output: `${CN_IMPORT}${FIXED_SITE}\nconst other = <div className={cn("m-2", on ? "grid" : "block")} />;`,
      errors: [template, { messageId: "concatClassName" }],
    },
    {
      name: "a finding that is not provable stays",
      code: `${SITE}\nconst other = <div className={\`m-2 \${tone}\`} />;`,
      output: `${CN_IMPORT}${FIXED_SITE}\nconst other = <div className={\`m-2 \${tone}\`} />;`,
      errors: [unfixed, template],
    },
    {
      name: "does not batch other findings when the file disables this rule",
      code: `import a from "a";\n// oxlint-disable-next-line @sarj/prefer-cn-class-composition\n${SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      output: `import a from "a";\n${CN_IMPORT}// oxlint-disable-next-line @sarj/prefer-cn-class-composition\n${FIXED_SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      errors: [template, { messageId: "concatClassName" }],
    },
    {
      name: "does not batch other findings when the file has a plugin-level disable directive",
      code: `import a from "a";\n// oxlint-disable-next-line @sarj\n${SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      output: `import a from "a";\n${CN_IMPORT}// oxlint-disable-next-line @sarj\n${FIXED_SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      errors: [template, { messageId: "concatClassName" }],
    },
    {
      name: "does not batch other findings when the file has a blank disable directive",
      code: `import a from "a";\n// oxlint-disable-next-line\n${SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      output: `import a from "a";\n${CN_IMPORT}// oxlint-disable-next-line\n${FIXED_SITE}\nconst other = <div className={"m-2 " + (on ? "grid" : "block")} />;`,
      errors: [template, { messageId: "concatClassName" }],
    },
    ...[
      ["a directive stays first", '"use client";\n\n', '"use client";\n\nimport { cn } from "@/lib/utils";\n'],
      ["a commented statement after a directive", '"use server";\n// why\n', '"use server";\nimport { cn } from "@/lib/utils";\n// why\n'],
      ["a commented statement after two directives", '"use strict";\n"use client";\n// why\n', '"use strict";\n"use client";\nimport { cn } from "@/lib/utils";\n// why\n'],
      ["between packages and relative paths", 'import a from "a"; // why\nimport b from "./b";\n', 'import a from "a"; // why\nimport { cn } from "@/lib/utils";\nimport b from "./b";\n'],
      ["sorted among aliases", 'import a from "@/a";\nimport z from "@/z";\n', 'import a from "@/a";\nimport { cn } from "@/lib/utils";\nimport z from "@/z";\n'],
      ["before the only later import", 'import b from "./b";\n', 'import { cn } from "@/lib/utils";\nimport b from "./b";\n'],
      ["a comment above the first import keeps its place", '// @ts-nocheck\nimport b from "./b";\n', '// @ts-nocheck\nimport b from "./b";\nimport { cn } from "@/lib/utils";\n'],
      ["joins an import of the helper module", 'import { label } from "@/lib/utils";\n', 'import { cn, label } from "@/lib/utils";\n'],
      ["joins a relative import of the helper module", 'import { label } from "../lib/utils";\n', 'import { cn, label } from "../lib/utils";\n'],
      ["not a type import", 'import type { Label } from "@/lib/utils";\n', 'import type { Label } from "@/lib/utils";\nimport { cn } from "@/lib/utils";\n'],
      ["quote and semicolon style", "import a from 'a'\n", "import a from 'a'\nimport { cn } from '@/lib/utils'\n"],
    ].map(([name, before, after]) => ({ name: `import: ${name}`, code: `${before}${SITE}`, output: `${after}${FIXED_SITE}`, errors: [template] })),
    ...[
      ["string variable", "const row = 'p-4'; const el = <div className={`${row} flex`} />;", "const row = 'p-4'; const el = <div className={cn(row, \"flex\")} />;"],
      ["nested template", "const el = <div className={`p-4 ${n > 1 ? `flex ${up ? 'mt-1' : 'mb-1'}` : ''}`} />;", "const el = <div className={cn(\"p-4\", n > 1 && `flex ${up ? 'mt-1' : 'mb-1'}`)} />;"],
      ["empty consequent negates condition", "const el = <div className={`p-4 ${on ? '' : 'flex'}`} />;", "const el = <div className={cn(\"p-4\", !on && 'flex')} />;"],
      ["empty consequent inverts equality", "const el = <div className={`p-4 ${mode === 'a' ? '' : 'flex'}`} />;", "const el = <div className={cn(\"p-4\", mode !== 'a' && 'flex')} />;"],
      ["nested empty ternary in alternate", "const el = <div className={`p-4 ${a ? 'flex' : n > 1 ? 'grid' : ''}`} />;", "const el = <div className={cn(\"p-4\", a ? 'flex' : n > 1 && 'grid')} />;"],
      ["nested empty ternary inside empty ternary", "const el = <div className={`p-4 ${a > 0 ? (b > 0 ? 'flex' : '') : ''}`} />;", "const el = <div className={cn(\"p-4\", a > 0 && (b > 0 && 'flex'))} />;"],
      ["boolean prop proof", "function Card({ active }: { active: boolean }) { return <div className={`p-4 ${active ? 'flex' : ''}`} />; }", "function Card({ active }: { active: boolean }) { return <div className={cn(\"p-4\", active && 'flex')} />; }"],
    ].map(([name, code, output]) => ({ name, code: code ?? "", output: `${CN_IMPORT}${output}`, errors: [template] })),
    ...[
      ["unproven condition in empty-alternate ternary", "`p-4 ${on ? 'flex' : ''}`"],
      ["negated condition in empty-consequent ternary", "`p-4 ${!on ? '' : 'flex'}`"],
      ["erased empty-alternate ternary", "`p-4 ${(n > 1 ? 'flex' : '') as string}`"],
      ["nested unproven empty-alternate ternary", "`p-4 ${a ? 'flex' : on ? 'grid' : ''}`"],
    ].map(([name, value]) => ({ name: `not fixed: ${name}`, code: `const el = <div className={${value}} />;`, output: null, errors: [unfixed] })),
    {
      name: "boolean guard in a filtered array",
      code: 'const el = <div className={["p-4", n > 1 && "flex"].filter(Boolean).join(" ")} />;',
      output: `${CN_IMPORT}const el = <div className={cn("p-4", n > 1 && "flex")} />;`,
      errors: [{ messageId: "concatClassName" }],
    },
    {
      name: "not fixed: non-boolean guard in a filtered array",
      code: 'const el = <div className={["p-4", count && "flex"].filter(Boolean).join(" ")} />;',
      output: null,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      name: "not fixed: erased non-boolean guard in a filtered array",
      code: 'const el = <div className={["p-4", ((n > 1) as unknown) && "flex"].filter(Boolean).join(" ")} />;',
      output: null,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      name: "not fixed: single static string in array join would trigger no-redundant-cn-wrapper",
      code: 'const el = <div className={["p-4"].join(" ")} />;',
      output: null,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      name: "not fixed: single static string in filtered array join",
      code: 'const el = <div className={["p-4"].filter(Boolean).join(" ")} />;',
      output: null,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
    },
    {
      name: "not fixed: imported plain helper still keeps conflicting classes as a suggestion",
      code: `${CN_IMPORT}const el = <div className={\`p-4 \${on ? "p-2" : ""}\`} />;`,
      output: null,
      errors: [{ ...template, suggestions: [{ messageId: "composeWithCn", output: `${CN_IMPORT}const el = <div className={cn("p-4", on ? "p-2" : "")} />;` }] }],
    },
    ...[
      ["conflicting classes in one branch", "`p-4 ${on ? 'p-2' : ''}`"],
      ["repeated class", "`p-4 flex ${on ? 'p-4' : ''}`"],
      ["false as a class", "`p-4 ${n > 1 && 'flex'}`"],
      ["undefined as a class", "`p-4 ${on ? 'flex' : undefined}`"],
      ["unknown value", "`p-4 ${tone}`"],
      ["non-breaking space", "`p-4 ${n > 1 ? 'foo\u00a0bar' : ''}`"],
      ["comment", "`p-4 ${/* why */ on ? 'flex' : ''}`"],
      ["tested for truthiness", "`${on ? 'flex' : ''} ${up ? 'p-1' : ''}` || 'p-4'"],
      ["too many combinations", `\`${Array.from({ length: 9 }, (_, index) => `\${c${index} ? 'x${index}' : 'y${index}'}`).join(" ")}\``],
    ].map(([name, value]) => ({ name: `not fixed: ${name}`, code: `const el = <div className={${value}} />;`, output: null, errors: [unfixed] })),
    { name: "not fixed: reassigned variable", code: "let row = 'p-4'; row = tone; const el = <div className={`${row} flex`} />;", output: null, errors: [unfixed] },
    ...["const f = (cn) => cn;", "type cn = string;", "cn();", 'import type { cn } from "@/lib/utils";', "// @ts-nocheck\n"]
      .map((before) => ({ name: `not fixed: no safe import beside ${before}`, code: `${before} ${SITE}`, output: null, errors: [unfixed] })),
    { name: "not fixed: no package", filename: "/repo/src/panel.tsx", code: SITE, output: null, errors: [unfixed] },
    {
      name: "local const template: autofixes and imports cn once when reused",
      code: "function TypeIcon({ crit }: { crit: boolean }) { const cls = `w-4 h-4 shrink-0 ${crit ? 'text-red-500' : 'text-blue-500'}`; return <><div className={cls} /><span className={cls} /></>; }",
      output: `${CN_IMPORT}function TypeIcon({ crit }: { crit: boolean }) { const cls = cn("w-4 h-4 shrink-0", crit ? 'text-red-500' : 'text-blue-500'); return <><div className={cls} /><span className={cls} /></>; }`,
      errors: [template],
    },
    {
      name: "local const template: converts boolean empty-branch ternary to &&",
      code: "function Row({ shaded }: { shaded: boolean }) { const cls = `flex items-center ${shaded === true ? 'bg-muted' : ''}`; return <div className={cls} />; }",
      output: `${CN_IMPORT}function Row({ shaded }: { shaded: boolean }) { const cls = cn("flex items-center", shaded === true && 'bg-muted'); return <div className={cls} />; }`,
      errors: [template],
    },
    {
      name: "local const concat: autofixes with explicit string type annotation",
      code: 'function Box({ on }: { on: boolean }) { const cls: string = "p-4 " + (on ? "flex" : "block"); return <div className={cls} />; }',
      output: `${CN_IMPORT}function Box({ on }: { on: boolean }) { const cls: string = cn("p-4", on ? "flex" : "block"); return <div className={cls} />; }`,
      errors: [{ messageId: "concatClassName" }],
    },
    {
      name: "local const filtered array join: autofixes",
      code: 'function Box({ n }: { n: number }) { const cls = ["p-4", n > 1 && "flex"].filter(Boolean).join(" "); return <div className={cls} />; }',
      output: `${CN_IMPORT}function Box({ n }: { n: number }) { const cls = cn("p-4", n > 1 && "flex"); return <div className={cls} />; }`,
      errors: [{ messageId: "concatClassName" }],
    },
    {
      name: "local const template passed to cn: autofixes without duplicating import",
      code: `${CN_IMPORT}function Box({ on }: { on: boolean }) { const cls = \`p-4 \${on ? "flex" : "block"}\`; return <div className={cn(cls, "m-2")} />; }`,
      output: `${CN_IMPORT}function Box({ on }: { on: boolean }) { const cls = cn("p-4", on ? "flex" : "block"); return <div className={cn(cls, "m-2")} />; }`,
      errors: [template],
    },
    {
      name: "local const template batched with inline template shares one import",
      code: `function Box({ on }: { on: boolean }) { const cls = \`w-4 \${on ? "text-red-500" : "text-blue-500"}\`; return <><div className={cls} /><span className={\`m-2 \${on ? "grid" : "inline"}\`} /></>; }`,
      output: `${CN_IMPORT}function Box({ on }: { on: boolean }) { const cls = cn("w-4", on ? "text-red-500" : "text-blue-500"); return <><div className={cls} /><span className={cn("m-2", on ? "grid" : "inline")} /></>; }`,
      errors: [template, template],
    },
    {
      name: "local const template through multi-hop alias: autofixes",
      code: 'function Box({ on }: { on: boolean }) { const base = `p-4 ${on ? "flex" : "block"}`; const cls = base; return <div className={cls} />; }',
      output: `${CN_IMPORT}function Box({ on }: { on: boolean }) { const base = cn("p-4", on ? "flex" : "block"); const cls = base; return <div className={cls} />; }`,
      errors: [template],
    },
    {
      name: "local const template not fixed when passed to clsx",
      code: 'import clsx from "clsx";\nfunction Box({ on }: { on: boolean }) { const cls = `p-4 ${on ? "flex" : "block"}`; return <div className={clsx(cls)} />; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed when alias is passed to twMerge",
      code: 'import { twMerge } from "tailwind-merge";\nfunction Box({ on }: { on: boolean }) { const base = `p-4 ${on ? "flex" : "block"}`; const cls = base; return <div className={twMerge(cls)} />; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed with narrow template-literal type annotation",
      code: 'function Box({ on }: { on: boolean }) { const cls: `p-4 ${"flex" | "block"}` = `p-4 ${on ? "flex" : "block"}`; return <div className={cls} />; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed with as const assertion",
      code: 'function Box({ on }: { on: boolean }) { const cls = `p-4 ${on ? "flex" : "block"}` as const; return <div className={cls} />; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed when downstream alias has narrow union annotation",
      code: 'function Box({ on }: { on: boolean }) { const base = `p-4 ${on ? "flex" : "block"}`; const narrow: "p-4 flex" | "p-4 block" = base; return <><div className={base} /><span className={narrow} /></>; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed when downstream alias uses satisfies",
      code: 'function Box({ on }: { on: boolean }) { const base = `p-4 ${on ? "flex" : "block"}`; const narrow = base satisfies `p-4 ${string}`; return <><div className={base} /><span className={narrow} /></>; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "local const template not fixed when JSX attribute uses satisfies on binding",
      code: 'function Box({ on }: { on: boolean }) { const base = `p-4 ${on ? "flex" : "block"}`; return <div className={base satisfies `p-4 ${string}`} />; }',
      output: null,
      errors: [unfixed],
    },
    {
      name: "shared ternary: wraps and auto-imports cn",
      code: `const el = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: reuses existing cn import",
      code: `${CN_IMPORT}const el = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: splices into direct cn call without nesting",
      code: `${CN_IMPORT}const el = <div className={cn("p-4", dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}", extra)} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("p-4", "${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs", extra)} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: splices sole argument into direct cn call",
      code: `${CN_IMPORT}const cls = cn(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`,
      output: `${CN_IMPORT}const cls = cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs");`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: strict subset with comparison rewrites to &&",
      code: `const el = <div className={items.length > 5 ? "${SHARED_BASE} min-h-40 divide-y" : "${SHARED_BASE} divide-y"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE} divide-y", items.length > 5 && "min-h-40")} />;`,
      errors: [sharedSix],
    },
    {
      name: "shared ternary: strict subset with boolean prop and logical test wraps test in parens",
      code: `function Card({ active, focus }: { active: boolean; focus: boolean }) { return <div className={active || focus ? "${SHARED_BASE} shadow-sm" : "${SHARED_BASE}"} />; }`,
      output: `${CN_IMPORT}function Card({ active, focus }: { active: boolean; focus: boolean }) { return <div className={cn("${SHARED_BASE}", (active || focus) && "shadow-sm")} />; }`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: empty left-only negates condition",
      code: `const el = <div className={dragging ? "${SHARED_BASE}" : "${SHARED_BASE} opacity-50"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", !dragging && "opacity-50")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: empty left-only inverts equality",
      code: `const el = <div className={mode === "idle" ? "${SHARED_BASE}" : "${SHARED_BASE} opacity-50"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", mode !== "idle" && "opacity-50")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: parenthesizes nested conditional test",
      code: `const el = <div className={(a ? b : c) ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", (a ? b : c) ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: parenthesizes sequence expression test",
      code: `const el = <div className={(log(), ok) ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", (log(), ok) ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: batches import when file disables an unrelated rule",
      code: `/* eslint-disable @sarj/prefer-semantic-colors -- custom palette */\nimport a from "a";\n${SITE}\nconst other = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `/* eslint-disable @sarj/prefer-semantic-colors -- custom palette */\nimport a from "a";\n${CN_IMPORT}${FIXED_SITE}\nconst other = <div className={cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [template, sharedFive],
    },
    {
      name: "shared ternary: hoists across 3-branch chained ternary",
      code: `const el = <span className={tone === "error" ? "${SHARED_BASE} bg-red-500" : tone === "info" ? "${SHARED_BASE} bg-blue-500" : "${SHARED_BASE} bg-green-500"} />;`,
      output: `${CN_IMPORT}const el = <span className={cn("${SHARED_BASE}", tone === "error" ? "bg-red-500" : tone === "info" ? "bg-blue-500" : "bg-green-500")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: hoists across 3-branch chained ternary with empty final branch",
      code: `const el = <span className={tone === "error" ? "${SHARED_BASE} bg-red-500" : tone === "info" ? "${SHARED_BASE} bg-blue-500" : "${SHARED_BASE}"} />;`,
      output: `${CN_IMPORT}const el = <span className={cn("${SHARED_BASE}", tone === "error" ? "bg-red-500" : tone === "info" && "bg-blue-500")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: hoists across 3-branch chained ternary with empty first branch",
      code: `const el = <span className={tone === "idle" ? "${SHARED_BASE}" : tone === "info" ? "${SHARED_BASE} bg-blue-500" : "${SHARED_BASE} bg-green-500"} />;`,
      output: `${CN_IMPORT}const el = <span className={cn("${SHARED_BASE}", tone !== "idle" && (tone === "info" ? "bg-blue-500" : "bg-green-500"))} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: hoists left-nested 3-branch ternary",
      code: `const el = <span className={a ? (b ? "${SHARED_BASE} bg-red-500" : "${SHARED_BASE} bg-blue-500") : "${SHARED_BASE} bg-green-500"} />;`,
      output: `${CN_IMPORT}const el = <span className={cn("${SHARED_BASE}", a ? (b ? "bg-red-500" : "bg-blue-500") : "bg-green-500")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: fixes local const passed only to className",
      code: `function Toggle({ light }: { light: boolean }) { const cls = light ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"; return <button className={cls} />; }`,
      output: `${CN_IMPORT}function Toggle({ light }: { light: boolean }) { const cls = cn("${SHARED_BASE}", light ? "bg-primary text-sm" : "bg-muted text-xs"); return <button className={cls} />; }`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: fixes local const passed to cn inside className",
      code: `${CN_IMPORT}function Toggle({ light }: { light: boolean }) { const cls = light ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"; return <button className={cn("p-2", cls)} />; }`,
      output: `${CN_IMPORT}function Toggle({ light }: { light: boolean }) { const cls = cn("${SHARED_BASE}", light ? "bg-primary text-sm" : "bg-muted text-xs"); return <button className={cn("p-2", cls)} />; }`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: fixes subset with Readonly prop type",
      code: `function List({ scroll }: Readonly<{ scroll: boolean }>) { return <ul className={scroll ? "${SHARED_BASE} max-h-56 overflow-y-auto" : "${SHARED_BASE}"} />; }`,
      output: `${CN_IMPORT}function List({ scroll }: Readonly<{ scroll: boolean }>) { return <ul className={cn("${SHARED_BASE}", scroll && "max-h-56 overflow-y-auto")} />; }`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: folds static string concatenation in branch",
      code: `const el = <div className={dragging ? "flex items-center " + "gap-2 rounded-md border bg-primary text-sm" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: batches import with template composition",
      code: `${SITE}\nconst other = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}${FIXED_SITE}\nconst other = <div className={cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [template, sharedFive],
    },
    {
      name: "shared ternary: wraps inside logical expression in JSX attribute",
      code: `const el = <div className={open && (dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}")} />;`,
      output: `${CN_IMPORT}const el = <div className={open && (cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs"))} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: wraps inner ternary of chained JSX conditional",
      code: `const el = <div className={primary ? "p-2" : dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={primary ? "p-2" : cn("${SHARED_BASE}", dragging ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "shared ternary: splices subset into existing cn call",
      code: `${CN_IMPORT}const cls = cn("w-full", count > 0 ? "${SHARED_BASE} font-bold" : "${SHARED_BASE}");`,
      output: `${CN_IMPORT}const cls = cn("w-full", "${SHARED_BASE}", count > 0 && "font-bold");`,
      errors: [sharedFive],
    },
    ...[
      ["comment inside ternary", `const el = <div className={dragging ? /* why */ "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`],
      ["tested for truthiness", `const el = <div className={(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}") || "p-2"} />;`],
      ["non-HTML whitespace in left", `const el = <div className={dragging ? "${SHARED_BASE} foo\\u00a0bar" : "${SHARED_RIGHT}"} />;`],
      ["non-HTML whitespace in right", `const el = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_BASE} foo\\u00a0bar"} />;`],
      ["erased type assertion on ternary", `const el = <div className={(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}") as string} />;`],
      ["erased type assertion inside cn", `${CN_IMPORT}const cls = cn((dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}") as string);`],
      ["const assertion wrapping nested ternary", `const el = <div className={(open ? (dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}") : "hidden") as const} />;`],
      ["const assertion on local class const", `function Card({ dragging }: { dragging: boolean }) { const cls = (dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}") as const; return <div className={cls} />; }`],
      ["narrow literal type annotation on local class const", `function Card({ dragging }: { dragging: boolean }) { const cls: "${SHARED_LEFT}" | "${SHARED_RIGHT}" = dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"; return <div className={cls} />; }`],
      ["local class const passed to clsx", `import clsx from "clsx";\nfunction Card({ dragging }: { dragging: boolean }) { const cls = dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"; return <div className={clsx(cls)} />; }`],
      ["local class const passed to twMerge", `import { twMerge } from "tailwind-merge";\nfunction Card({ dragging }: { dragging: boolean }) { const cls = dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"; return <div className={twMerge(cls)} />; }`],
      ["outer sibling also shares 5 classes", `const el = <div className={a ? "${SHARED_BASE} bg-red-500" : open && (b ? "${SHARED_BASE} bg-blue-500" : "${SHARED_BASE} bg-green-500")} />;`],
      ["parenthesized sole arg in cn", `${CN_IMPORT}const cls = cn((dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"));`],
      ["parenthesized second arg in cn", `${CN_IMPORT}const cls = cn("p-4", (dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"));`],
      ["nested logical inside cn", `${CN_IMPORT}const cls = cn(open && (dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"));`],
      ["nested conditional inside cn", `${CN_IMPORT}const cls = cn(primary ? "p-2" : dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`],
      ["array inside cn", `${CN_IMPORT}const cls = cn([dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"]);`],
      ["inside clsx", `${CN_IMPORT}import clsx from "clsx";\nconst cls = clsx(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`],
      ["inside twMerge", `import { twMerge } from "tailwind-merge";\nconst cls = twMerge(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`],
      ["unimported cn call", `const cls = cn(dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`],
      ["inside whole-token template", `const el = <div className={\`bg-\${tone} \${dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"}\`} />;`],
      ["conflicting classes in left branch", `const el = <div className={dragging ? "p-2 ${SHARED_BASE} p-4" : "${SHARED_RIGHT}"} />;`],
      ["conflicting classes in right branch", `const el = <div className={dragging ? "${SHARED_LEFT}" : "p-2 ${SHARED_BASE} p-4"} />;`],
      ["duplicate class in left branch", `const el = <div className={dragging ? "flex ${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`],
      ["reordering conflict in left branch", `const el = <div className={dragging ? "p-4 flex items-center gap-2 rounded px-2" : "flex items-center gap-2 rounded px-2 text-xs"} />;`],
      ["reordering conflict in right branch", `const el = <div className={dragging ? "flex items-center gap-2 rounded px-2 text-xs" : "p-4 flex items-center gap-2 rounded px-2"} />;`],
      ["reordering rounded shorthand conflict", `const el = <div className={dragging ? "rounded-2xl flex items-center gap-2 p-4 rounded-tr-sm" : "flex items-center gap-2 p-4 rounded-tr-sm bg-muted"} />;`],
      ["unproven boolean in strict subset", `const el = <div className={count ? "${SHARED_BASE} shadow-sm" : "${SHARED_BASE}"} />;`],
      ["unnegatable condition in strict subset", `const el = <div className={!flag ? "${SHARED_BASE}" : "${SHARED_BASE} shadow-sm"} />;`],
    ].map(([name, code]) => ({ name: `shared ternary not fixed: ${name}`, code: code ?? "", output: null, errors: [sharedFive] })),
    {
      name: "shared ternary not fixed: no package",
      filename: "/repo/src/panel.tsx",
      code: `const el = <div className={dragging ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: null,
      errors: [sharedFive],
    },
  ],
}));

const helperCases: [string, string, boolean][] = [
  ["spread argument", `${MERGE_IMPORTS}export const cn = (...inputs: ClassValue[]) => twMerge(clsx(...inputs));`, true],
  ["default clsx import", `import clsx, { type ClassValue } from "clsx"; import { twMerge } from "tailwind-merge"; export function cn(...v: ClassValue[]) { return twMerge(clsx(v)) }`, true],
  ["extendTailwindMerge", `import { clsx, type ClassValue } from "clsx"; import { extendTailwindMerge } from "tailwind-merge"; const twMerge = extendTailwindMerge({}); export function cn(...v: ClassValue[]) { return twMerge(clsx(v)); }`, false],
  ["renamed twMerge", `import { clsx, type ClassValue } from "clsx"; import { twJoin as twMerge } from "tailwind-merge"; export function cn(...v: ClassValue[]) { return twMerge(clsx(v)); }`, false],
  ["join", "export function cn(...parts: string[]) { return parts.join(' '); }", false],
  ["extra work", `${MERGE_IMPORTS}export function cn(...v: ClassValue[]) { return twMerge(clsx(v, "x")); }`, false],
  ["not exported", `${MERGE_IMPORTS}function cn(...v: ClassValue[]) { return twMerge(clsx(v)); }`, false],
  ["client module", `"use client"; ${PLAIN_HELPER}`, false],
  ["server module", `import "server-only"; ${PLAIN_HELPER}`, false],
];

ruleTester({ lang: "tsx" }).run("prefer-cn-class-composition helper source", rule, {
  valid: [],
  invalid: [
    ...helperCases.map(([name, source, plain]) => ({
      name, filename: project({ "lib/utils.ts": source }), code: SITE, output: plain ? `${CN_IMPORT}${FIXED_SITE}` : null, errors: [unfixed],
    })),
    {
      name: "an imported custom helper keeps the suggestion",
      filename: project({ "lib/utils.ts": "export const cn = (...parts: string[]) => parts.join(' ');" }),
      code: `${CN_IMPORT}const el = <div className={\`p-4 \${on ? 'flex' : 'block'}\`} />;`,
      output: null,
      errors: [{ ...template, suggestions: [{ messageId: "composeWithCn", output: `${CN_IMPORT}const el = <div className={cn("p-4", on ? 'flex' : 'block')} />;` }] }],
    },
    {
      name: "shared ternary not fixed with imported custom cn helper",
      filename: project({ "lib/utils.ts": "export const cn = (...parts: string[]) => parts.join(' ');" }),
      code: `${CN_IMPORT}const el = <div className={on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: null,
      errors: [sharedFive],
    },
    {
      name: "shared ternary not spliced with imported custom cn helper",
      filename: project({ "lib/utils.ts": "export const cn = (...parts: string[]) => parts.join(' ');" }),
      code: `${CN_IMPORT}const cls = cn(on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}");`,
      output: null,
      errors: [sharedFive],
    },
    {
      name: "shared ternary not fixed when package pins tailwind-merge v2",
      filename: project({ "package.json": '{"dependencies":{"tailwind-merge":"^2.5.5"}}', "lib/utils.ts": PLAIN_HELPER }),
      code: `const el = <div className={on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: null,
      errors: [sharedFive],
    },
    {
      name: "shared ternary not fixed when workspace root pins tailwind-merge v2",
      filename: join(
        dirname(project({
          "package.json": '{"dependencies":{"tailwind-merge":"^2.5.5"}}',
          "apps/web/package.json": "{}",
          "apps/web/tsconfig.json": ALIASES,
          "apps/web/lib/utils.ts": PLAIN_HELPER,
        })),
        "../apps/web/components/panel.tsx",
      ),
      code: `const el = <div className={on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: null,
      errors: [sharedFive],
    },
    ...[
      ["catalog protocol", "catalog:"],
      ["disjunctive range", "2 || 3"],
      ["bounded v2 range", ">=2 <3"],
      ["npm alias", "npm:tailwind-merge@^3.0.0"],
      ["workspace wildcard", "workspace:*"],
    ].map(([label, spec]) => ({
      name: `shared ternary not fixed when package uses non-v3 tailwind-merge spec (${label})`,
      filename: project({ "package.json": JSON.stringify({ dependencies: { "tailwind-merge": spec } }), "lib/utils.ts": PLAIN_HELPER }),
      code: `const el = <div className={on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: null,
      errors: [sharedFive],
    })),
    {
      name: "shared ternary fixed when package pins tailwind-merge v3",
      filename: project({ "package.json": '{"dependencies":{"tailwind-merge":"^3.0.0"}}', "lib/utils.ts": PLAIN_HELPER }),
      code: `const el = <div className={on ? "${SHARED_LEFT}" : "${SHARED_RIGHT}"} />;`,
      output: `${CN_IMPORT}const el = <div className={cn("${SHARED_BASE}", on ? "bg-primary text-sm" : "bg-muted text-xs")} />;`,
      errors: [sharedFive],
    },
    {
      name: "components.json names the helper",
      filename: project({ "components.json": '{"aliases":{"utils":"@/shared/classes"}}', "shared/classes.ts": PLAIN_HELPER, "lib/utils.ts": PLAIN_HELPER }),
      code: SITE, output: `import { cn } from "@/shared/classes";\n${FIXED_SITE}`, errors: [template],
    },
    { name: "@/lib/cn", filename: project({ "lib/cn.ts": PLAIN_HELPER }), code: SITE, output: `import { cn } from "@/lib/cn";\n${FIXED_SITE}`, errors: [template] },
    { name: "alias not configured", filename: project({ "tsconfig.json": "{}", "lib/utils.ts": PLAIN_HELPER }), code: SITE, output: null, errors: [unfixed] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-cn-class-composition"])).resolves.toBeGreaterThan(0);
});
