// vitest: shared-module-graph
import { NO_REDUNDANT_CN_WRAPPER_DOCUMENTATION as DOCS } from "../../src/docs/no-redundant-cn-wrapper.js";
import rule from "../../src/rules/no-redundant-cn-wrapper.js";
import { ruleTester } from "./_tester.js";

const [directClassesAndProps, redundantCnAndBooleanTernary] = DOCS.examples;

ruleTester().run("no-redundant-cn-wrapper", rule, {
  valid: [
    { filename: "src/badge.tsx", code: directClassesAndProps.files[0].source },
    { filename: "src/badge.tsx", code: "const cls = cn('px-2', className);" },
    { filename: "src/badge.tsx", code: "const cls = cn(active ? 'bg-primary' : 'bg-muted');" },
    { filename: "src/badge.tsx", code: "const el = <Button disabled={isLoading} aria-busy={isSaving} />;" },
    { filename: "src/badge.tsx", code: "const el = <Button label={ok ? 'yes' : 'no'} />;" },
    { filename: "src/badge.test.tsx", code: redundantCnAndBooleanTernary.files[0].source },
  ],
  invalid: [
    {
      filename: "src/badge.tsx",
      code: "const el = <div className={cn('flex items-center')} />;",
      output: 'const el = <div className="flex items-center" />;',
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = clsx('foo');",
      output: "const cls = 'foo';",
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const a = twMerge('p-2'); const b = cx('base', active ? 'text-primary' : ''); const c = classNames('gap-2');",
      output: "const a = 'p-2'; const b = cx('base', active && 'text-primary'); const c = 'gap-2';",
      errors: [
        { messageId: "singleStaticClass" },
        { messageId: "redundantEmptyTernary" },
        { messageId: "singleStaticClass" },
      ],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('base', cond ? 'foo' : '');",
      output: "const cls = cn('base', cond && 'foo');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(a || b ? 'foo' : undefined);",
      output: "const cls = cn((a || b) && 'foo');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('base', isHidden ? '' : 'block');",
      output: "const cls = cn('base', !isHidden && 'block');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(a || b ? null : 'block');",
      output: "const cls = cn(!(a || b) && 'block');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(status === 'idle' ? '' : 'animate-pulse');",
      output: "const cls = cn(status !== 'idle' && 'animate-pulse');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(mode !== 'dark' ? false : 'bg-card');",
      output: "const cls = cn(mode === 'dark' && 'bg-card');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(!isReady ? '' : 'opacity-100');",
      output: null,
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={isLoading ? true : false} />;",
      output: "const el = <button disabled={isLoading} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={a && b ? false : true} />;",
      output: "const el = <button disabled={!(a && b)} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={status === 'ready' ? false : true} />;",
      output: "const el = <button disabled={status !== 'ready'} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <div className={cn(['flex items-center'])} />;",
      output: 'const el = <div className="flex items-center" />;',
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = clsx(['base', cond ? 'foo' : '', isHidden ? null : 'block']);",
      output: "const cls = clsx(['base', cond && 'foo', !isHidden && 'block']);",
      errors: [
        { messageId: "redundantEmptyTernary" },
        { messageId: "redundantEmptyTernary" },
      ],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(primary ? 'bg-primary' : secondary ? 'bg-secondary' : '');",
      output: "const cls = cn(primary ? 'bg-primary' : secondary && 'bg-secondary');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: redundantCnAndBooleanTernary.files[0].source,
      output: "import { cn } from './cn';\nexport function Badge({ active, disabled }: { active: boolean; disabled: boolean }) {\n  return <button className=\"flex items-center\" disabled={disabled} data-cls={cn(active && 'font-bold')}>Save</button>;\n}\n",
      errors: [
        { messageId: "singleStaticClass" },
        { messageId: "redundantBooleanProp" },
        { messageId: "redundantEmptyTernary" },
      ],
    },
  ],
});
