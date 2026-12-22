import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-cn-class-composition.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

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
    { filename: "src/a.tsx", code: "const el = <div className={['a', 'b'].join('-')} />;" },
    { filename: "src/a.tsx", code: "const label = active ? '' : '';" },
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
      code: "const el = <div className={['flex gap-2', active && 'bg-primary'].filter(Boolean).join(' ')} />;",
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
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-cn-class-composition"])).resolves.toBeGreaterThan(0);
});
