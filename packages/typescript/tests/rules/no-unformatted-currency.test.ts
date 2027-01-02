import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unformatted-currency.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const errors = [{ messageId: "noUnformattedCurrency" }];

ruleTester({ lang: "tsx" }).run("no-unformatted-currency", rule, withDefaults({ filename: "src/receipt.tsx" }, {
  valid: [
    { name: "currency formatter", code: "const text = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'SAR' }).format(total);" },
    { name: "toLocaleString", code: "const text = `SAR ${total.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;" },
    { name: "toFixed owned by sibling rule", code: "const text = `$${total.toFixed(2)}`;" },
    { name: "formatted string parameter", code: "function label(formatted: string) { return `SAR ${formatted}`; }" },
    { name: "String wrapping a known string", code: "function label(formatted: string) { return `SAR ${String(formatted)}`; }" },
    { name: "String wrapping a formatted local", code: "const s = total.toLocaleString('en-US'); const text = `SAR ${String(s)}`;" },
    { name: "unknown identifier without type", code: "const text = `SAR ${formatted}`;" },
    { name: "small integer constant", code: "const FEE = 15; const text = `SAR ${String(FEE)}`; const inline = `SAR ${50}`;" },
    { name: "compact scale fallback bounded below grouping threshold", code: "function compact(v: number) { if (v <= 0) return 'none'; if (v >= 1000) return `SAR ${Math.round(v / 1000)}K`; const n = Math.round(v); return `SAR ${n}`; }" },
    { name: "compact scale fallback with Math.max clamp", code: "function compact(v: number) { const n = Math.max(0, Math.round(v)); if (n >= 1000) return `SAR ${Math.round(n / 1000)}K`; return `SAR ${n}`; }" },
    { name: "compact scale fallback with combined OR guard and else branch", code: "function compact(v: number) { if (v <= 0 || v >= 1000) return 'other'; return `SAR ${Math.round(v)}`; } function compactElse(v: number) { if (v <= 0) return 'none'; if (v >= 1000) { return 'big'; } else { return `SAR ${Math.round(v)}`; } }" },
    { name: "String wrapping known string expressions", code: "type Formatted = string; function labels(s: string | null, p: string, raw: unknown, f: Formatted, { shown = '0.00' }: { shown?: string }) { return [`SAR ${String(s ?? '0.00')}`, `SAR ${String(p + shown)}`, `SAR ${String(raw as string)}`, `SAR ${String(f)}`]; }" },
    { name: "right nested exchange rate concatenation", code: "function rateText(rate: number) { return '1 USD = ' + (rate + ' SAR'); }" },
    { name: "spreadsheet cell and SQL placeholder and regex replacement", code: "function nonMoney(row: number, i: number, s: string, g: number) { return [`$A$${row}`, `$A$1:$B$${row}`, `WHERE id = $${i}`, `SELECT * FROM items LIMIT $${i}`, `INSERT INTO items (a) VALUES ($${i})`, `UPDATE items SET name = $${i}`, s.replace(/(\\w+)/, `$${g}`)]; }" },
    { name: "scaled amount", code: "function scaled(v: number) { return [`$${Math.round(v)}M`, `${Math.round(v)} مليون ريال`]; }" },
    { name: "exchange rate", code: "function rateText(rate: number, currency: string) { return [`1 USD = ${rate} SAR`, `1 USD = SAR ${rate}`, `1 USD = ${rate} ${currency}`, `1.00 = ${currency} ${rate}`, '1 USD = ' + (rate + ' ' + currency), `EUR/USD ${rate}`]; }" },
    { name: "mixed currency and non-currency ternary", code: "function show(n: number, isMoney: boolean) { return `${String(n)} ${isMoney ? 'SAR' : 'points'}`; }" },
    { name: "non-currency concat template and mutated lookup table", code: "const UNITS: Record<string, string> = { ar: 'ريال' }; UNITS.en = 'pts'; const CFG = { currency: 'points' } as const; function show(count: number, unit: string, currency: string, lang: string) { return [count + ` ${unit} (` + currency + ')', `${String(count)} ${UNITS[lang]}`, `${String(count)} ${CFG.currency}`]; }" },
    { name: "PHC password hash", code: "const hash = [`${prefix}$${String(iterations)}$${salt}`, 'Hash: ' + ('$' + String(iterations)) + '$'];" },
    { name: "spreadsheet cell range", code: "const range = `${prefix}$1:$${String(rows)}`;" },
    { name: "non decimal radix toString", code: "function hex(n: number) { return `SAR ${n.toString(16)}`; }" },
    { name: "code inside a longer word", code: "function tag(n: number) { return `NOSAR ${n} SARJ`; }" },
    { name: "condition not shown", code: "function label(amount: number, shown: string) { return `SAR ${amount > 0 ? shown : '0.00'}`; }" },
    { name: "JSX attribute", code: "function Bar({ amount }: { amount: number }) { return <div data-amount={amount} title='$' />; }" },
    { name: "shadowed String global", code: "const String = (n: number) => n.toLocaleString('en-US'); const text = `SAR ${String(total)}`;" },
    { name: "test file", filename: "src/receipt.test.tsx", code: "const text = `SAR ${String(total)}`;" },
    { name: "command line module", code: "import { argv } from 'node:process';\nconst text = `$${String(total)}`;" },
    { name: "backend package", filename: "/srv/api/receipt.ts", code: "const text = `SAR ${String(total)}`;" },
  ],
  invalid: [
    { name: "String call after currency code", code: "const text = `Paid SAR ${String(payload.total)}`;", errors },
    { name: "String call before Arabic currency", code: "const text = `تم السداد ${String(payload.total)} ريال`;", errors },
    { name: "String call after dollar sign", code: "const text = `Up to $${String(maxUsd)}.`;", errors },
    { name: "String call with large constant", code: "const CAP = 1500; const text = `$${String(CAP)}`;", errors },
    { name: "toString on typed number", code: "function show(amount: number) { return `SAR ${amount.toString()}`; }", errors },
    { name: "toString base ten on typed number", code: "function show(amount: number) { return `SAR ${amount.toString(10)}`; }", errors },
    { name: "raw typed parameter", code: "function sms(amount: number) { return `SAR ${amount}`; }", errors },
    { name: "raw destructured parameter", code: "function Receipt({ amount }: { readonly amount: number }) { return <p>{`SAR ${amount}`}</p>; }", errors },
    { name: "raw local interface member", code: "interface Bill { readonly amount: number }\nfunction line(bill: Bill) { return `${bill.amount} ر.س`; }", errors },
    { name: "raw let numeric accumulator", code: "let total = 0; total += fee; const text = `SAR ${total}`;", errors },
    { name: "arithmetic and Math rounding", code: "function calc(price: number, fee: number, vat: number) { return [`${Math.round(price)} ريال`, `SAR ${fee + vat}`, `SAR ${fee * 2}`]; }", errors: [...errors, ...errors, ...errors] },
    { name: "concatenation reports numeric sum once", code: "function sum(fee: number, vat: number) { return [fee + vat + ' SAR', 'Total: $' + (fee + vat) + '.']; }", errors: [...errors, ...errors] },
    { name: "JSX children with raw number and String", code: "function Row({ amount }: { amount: number }) { return <><b>SAR {amount}</b><b>SAR{' '}{String(total)}</b></>; }", errors: [...errors, ...errors] },
    { name: "conditional and nullish branches", code: "function label(hidden: boolean, amount: number | null) { return [`SAR ${hidden ? '••••' : String(amount)}`, `$${amount ?? 1500}`]; }", errors: [...errors, ...errors, ...errors] },
    { name: "fractional literal drops trailing zero", code: "const text = `SAR ${12.50}`;", errors },
    { name: "unbounded rounded variable without upper guard", code: "function show(v: number) { const n = Math.round(v); return `SAR ${n}`; }", errors },
    { name: "negative small integer literal and constant", code: "const CREDIT = -50; const text = [`SAR ${-50}`, `SAR ${String(CREDIT)}`];", errors: [...errors, ...errors] },
    { name: "Math.abs with only positive upper guard or mutated guarded variable", code: "function badAbs(v: number) { if (v >= 1000) return 'big'; return `SAR ${Math.round(Math.abs(v))}`; } function badMut(v: number) { if (v < 0 || v >= 1000) return 'x'; v = v * 100; return `SAR ${Math.round(v)}`; }", errors: [...errors, ...errors] },
    { name: "Number.parse, as number, nullish numeric, alias, extends and destructured local", code: "type Money = number; interface Base { amount: Money } interface Sub extends Base { id: string } function show(raw: string, x: unknown, a: number | null, sub: Sub, { fee = 0 }: { fee?: number }) { const { amount } = sub; const total = a ?? 0; return [`SAR ${Number.parseFloat(raw)}`, `SAR ${x as number}`, `SAR ${total}`, `SAR ${amount}`, `SAR ${fee}`, 'SAR ' + (fee + ' / mo')]; }", errors: [...errors, ...errors, ...errors, ...errors, ...errors, ...errors] },
    { name: "USD amounts after equals sign or English words", code: "function copy(total: number, min: number, max: number, maxUsd: number, cap: number) { return [`Total = $${total}`, `Between $${min} and $${max}`, `Pay $${min} or $${max}`, `Monthly limit $${String(maxUsd)}`, `Paid in $${total}`, `Set $${cap}`, `Update your budget and set limit $${cap}`, `Select a plan from our tiers ($${total}/mo)`, `Delete from cart ($${total})`, `Orders where total > $${min}`]; }", errors: [...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors] },
    { name: "bilingual currency ternary and constant currency beside unformatted amount", code: "const DEFAULT_CURRENCY = 'SAR'; const UNITS = { ar: 'ريال', en: 'SAR' } as const; function show(amount: number, ar: boolean, lang: 'ar' | 'en', currency: string) { return [`${lang === 'en' ? 'SAR' : 'ريال'} ${String(amount)}`, `~${Math.round(amount)} ${ar ? 'ر.س/م²/سنة' : 'SAR/sqm/yr'}`, `${String(amount)} ${DEFAULT_CURRENCY}`, `${String(amount)} ${currency}`, `${String(amount)} ${UNITS[lang]}`]; }", errors: [...errors, ...errors, ...errors, ...errors, ...errors] },
    { name: "JSX bilingual currency expression beside Math.round", code: "function Card({ anchor, ar }: { anchor: number; ar: boolean }) { return <span>~{Math.round(anchor)} {ar ? 'ر.س/م²/سنة' : 'SAR/sqm/yr'}</span>; }", errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unformatted-currency"])).resolves.toBeGreaterThan(0);
});
