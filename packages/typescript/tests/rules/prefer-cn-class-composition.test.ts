import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-cn-class-composition.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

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
    { filename: "src/a.test.tsx", code: "const el = <span className={`size-4 ${x}`} />;" },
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
      code: `${IMPORTS}const el = <div className={[S.card, n > 1 && S.row, on ? S.on : ""].filter(Boolean).join(" ")} />;`,
      output: `${IMPORTS}const el = <div className={cn(S.card, n > 1 && S.row, on ? S.on : "")} />;`,
      errors: [{ messageId: "concatClassName", suggestions: [] }],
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

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-cn-class-composition"])).resolves.toBeGreaterThan(0);
});
