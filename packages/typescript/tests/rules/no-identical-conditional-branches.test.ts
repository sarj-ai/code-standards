// vitest: shared-module-graph
import { NO_IDENTICAL_CONDITIONAL_BRANCHES_DOCUMENTATION as DOCS } from "../../src/docs/no-identical-conditional-branches.js";
import rule from "../../src/rules/no-identical-conditional-branches.js";
import { ruleTester, withDefaults } from "./_tester.js";

const [sameBranches, differentBranches] = DOCS.examples;

ruleTester({ lang: "tsx" }).run("no-identical-conditional-branches", rule, withDefaults({ filename: "src/badge.tsx" }, {
  valid: [
    differentBranches.files[0].source,
    "const a = c ? 1 : '1';",
    "const a = c ? 'x' : 'x ';",
    "const a = c ? b : b.c;",
    "const a = c ? b.c : b?.c;",
    "const a = c ? <b>x</b> : <i>x</i>;",
    "const a = c ? `${x}` : `${y}`;",
    "const a = offset === 0 ? '' : ' ';",
    "const a = compact ? `${amount}SAR` : `${amount} SAR`;",
    "const a = isText(value) ? show(value) : show(value);",
    "const a = typeof row.id === 'string' ? new Id(row.id) : new Id(row.id);",
    "const a = isText(value) ? [show(value!)] : [show(value!)];",
    "function label(value: string | number) { const isText = typeof value === 'string'; return isText ? show(value) : show(value); }",
    "function label(value: string | number) { const row = { value }; return typeof value === 'string' ? show(row) : show(row); }",
    "function render({ kind, format, value }: Cell) { return kind === 'count' ? format(value) : format(value); }",
    "function render([kind = 'count', value = 1]: Cell) { return kind === 'count' ? format(value) : format(value); }",
    "function render([kind, value = 1, ...rest]: Cell) { return kind === 'count' ? format(rest) : format(rest); }",
    "const a = typeof value === 'string' ? put({ value }) : put({ value });",
    "const a = parts.length === 1 ? join(...parts) : join(...parts);",
    "const a = parts.length === 1 ? join(rows[parts]) : join(rows[parts]);",
    { filename: "src/generated/badge.tsx", code: sameBranches.files[0].source },
  ],
  invalid: [
    sameBranches.files[0].source,
    "const a = c ? x.y( 1 ) : x.y(1);",
    "const a = c === 'a' ? undefined : undefined;",
    "const a = <p className={open ? '' : ''} />;",
    "const a = open ? <b>x</b> : <b>x</b>;",
    "const a = c ? rate(1) + d : rate(1) + d;",
    "const a = b ? 1 : c ? 2 : 2;",
    "const a = c ? /* warm */ 1 : 1;",
    "const a = isReady() ? 1 : 1;",
    "const a = open ? show(row.open) : show(row.open);",
    "const a = open ? show({ open: 1 }) : show({ open: 1 });",
    "function label(lang: Lang, text: Lang) { return lang === 'ar' ? show(text) : show(text); }",
  ].map((code) => ({ code, errors: [{ messageId: "identical" }], output: null })),
}));
