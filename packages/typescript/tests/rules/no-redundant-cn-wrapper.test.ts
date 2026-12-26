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
      code: "const cls = cn('text-red-500 text-blue-500');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('text-sm text-lg');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('hidden flex');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('px-2 p-4');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('rounded rounded-lg');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('mt-2 -mt-1');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('p-4 px-2 border border-red-500 hover:p-2');",
      output: "const cls = 'p-4 px-2 border border-red-500 hover:p-2';",
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "function B({ isOpen }: { isOpen?: boolean }) { return <input checked={isOpen ? true : false} />; }",
      output: null,
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "interface Props { busy: boolean } function B({ busy }: Props) { return <button disabled={busy ? true : false} />; }",
      output: "interface Props { busy: boolean } function B({ busy }: Props) { return <button disabled={busy} />; }",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const [busy, setBusy] = useState(false); const el = <button disabled={busy ? true : false} />;",
      output: "const [busy, setBusy] = useState(false); const el = <button disabled={busy} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={(p.v as string) ? false : true} />;",
      output: "const el = <button disabled={!(p.v as string)} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={p.name ? true : false} />;",
      output: null,
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={p.name ? false : true} />;",
      output: "const el = <button disabled={!p.name} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={(p.role || 'guest') === 'admin' ? false : true} />;",
      output: "const el = <button disabled={(p.role || 'guest') !== 'admin'} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const el = <button disabled={count > 0 ? true : false} />;",
      output: "const el = <button disabled={count > 0} />;",
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "function B({ busy }: { busy?: boolean }) { return <button disabled={busy ? true : false} />; }",
      output: null,
      errors: [{ messageId: "redundantBooleanProp" }],
    },
    {
      filename: "src/badge.tsx",
      code: "import classNames from 'classnames/bind'; const cx = classNames.bind(styles); const cls = cx('button');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "import classNames from 'classnames/bind'; const cls = classNames('button');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('px-2 py-1 px-4');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn(/* keep in step with Nav */ 'flex gap-2');",
      output: null,
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('px-2 py-1 text-sm text-muted');",
      output: "const cls = 'px-2 py-1 text-sm text-muted';",
      errors: [{ messageId: "singleStaticClass" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('p', (s || fb) === 'open' ? '' : 'red');",
      output: "const cls = cn('p', (s || fb) !== 'open' && 'red');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('p', (s ?? fb) === 'open' ? '' : 'red');",
      output: "const cls = cn('p', (s ?? fb) !== 'open' && 'red');",
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "function cn(...names: string[]) { return names.join(' '); } const cls = cn('p', on ? 'red' : '');",
      output: null,
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
    {
      filename: "src/badge.tsx",
      code: "const cls = cn('p', on ? 'red' : /* keep in step with Nav */ '');",
      output: null,
      errors: [{ messageId: "redundantEmptyTernary" }],
    },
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
