import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-fixed-point-currency.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const errors = [{ messageId: "noFixedPointCurrency" }];

ruleTester({ lang: "tsx" }).run("no-fixed-point-currency", rule, withDefaults({ filename: "src/total.tsx" }, {
  valid: [
    { name: "currency formatter", code: "const text = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(total);" },
    { name: "a measurement", code: "const text = `${seconds.toFixed(1)} s, ${size.toFixed(2)} MiB`;" },
    { name: "an amount already scaled", code: "const text = `$${(total / 1e6).toFixed(1)}M`; const view = <b>SAR {(total / 1e6).toFixed(2)} Million</b>;" },
    { name: "an exchange rate", code: "const text = [`1 USD = ${rate.toFixed(4)} SAR`, `1 USD = SAR ${rate.toFixed(4)}`, `1 ${code} = SAR ${rate.toFixed(4)}`, `1 USD = ${rate.toFixed(4)} ${currency}`, `1.00 = ${currency} ${rate.toFixed(2)}`, `EUR/USD ${rate.toFixed(4)}`, '1 USD = ' + (rate.toFixed(4) + ' SAR'), '1 USD = ' + (rate.toFixed(4) + ' ' + currency), '1 USD = ' + (currency + ' ' + rate.toFixed(4))];" },
    { name: "mixed currency and non-currency ternary", code: "const text = `${value.toFixed(2)} ${isMoney ? 'SAR' : 'pts'}`;" },
    { name: "template starting with space in concat does not skip across body", code: "function f(weight: number, unit: string, currency: string) { return weight.toFixed(1) + ` ${unit} (` + currency + ')'; }" },
    { name: "scaled amount separated by whitespace concat", code: "const text = [currency + ' ' + amount.toFixed(1) + ' ' + 'M', '$' + amount.toFixed(1) + ' ' + 'M'];" },
    { name: "JSX exchange rate across whitespace or string expression", code: "function R({ currency, rate }: { currency: string; rate: number }) { return <><span>1 USD = {' '}{currency} {rate.toFixed(4)}</span><span>{'1 USD = '}{currency} {rate.toFixed(4)}</span></>; }" },
    { name: "mutated or dynamic-key or non-currency local object lookup", code: "const UNITS: Record<string, string> = { ar: 'ريال' }; UNITS.en = 'pts'; const DYN = { ar: 'ريال', [key]: 'pts' }; const CFG = { currency: 'points' } as const; const text = [`${n.toFixed(2)} ${UNITS[lang]}`, `${n.toFixed(2)} ${DYN.ar}`, `${n.toFixed(2)} ${CFG.currency}`];" },
    { name: "FX slash pair and rate text inside currency expression", code: "function Fx({ base, currency, isAr, rate }: { base: string; currency: string; isAr: boolean; rate: number }) { const prefix = isAr ? '1 دولار = ريال ' : '1 USD = SAR '; return <><span>{`${base}/${currency} ${rate.toFixed(4)}`}</span><span>{`EUR/${isAr ? 'دولار' : 'USD'} ${rate.toFixed(4)}`}</span><span>EUR/{currency} {rate.toFixed(4)}</span><span>{'EUR/' + currency + ' ' + rate.toFixed(4)}</span><span>{`${prefix}${rate.toFixed(4)}`}</span><span>{`1 ر.س = ${currency} ${rate.toFixed(4)}`}</span></>; }" },
    { name: "nested right-branch and left-branch rate or scale concatenations", code: "function R({ amount, currency, rate }: { amount: number; currency: string; rate: number }) { return <><span>{'Total: ' + ('$' + amount.toFixed(1)) + 'M'}</span><span>{'Total: ' + (currency + ' ' + amount.toFixed(1)) + 'M'}</span><span>{'Total: ' + (currency + ' ' + amount.toFixed(1) + ' ') + 'M'}</span><span>{currency + ' ' + amount.toFixed(1) + ('M' + ' total')}</span><span>{currency + ' ' + amount.toFixed(1) + ' ' + ('M' + ' total')}</span><span>{'1 USD = ' + 'SAR ' + rate.toFixed(4)}</span><span>{'1 USD = ' + ' ' + rate.toFixed(4) + ' SAR'}</span><span>{'1 USD = ' + ' ' + rate.toFixed(4) + ' ' + currency}</span><span>1 USD = {'SAR'} {rate.toFixed(4)}</span></>; }" },
    { name: "local non-currency let, hoisted const, and aliased object", code: "function Score1({ count }: { count: number }) { let currency = 'points'; return <span>{count.toFixed(2)} {currency}</span>; } function Score2({ count }: { count: number }) { return <span>{count.toFixed(2)} {HOISTED.currency}</span>; } const HOISTED = { currency: 'points' } as const; const BASE = { currency: 'points' } as const; const ALIAS = BASE; function Score3({ count }: { count: number }) { return <span>{count.toFixed(2)} {ALIAS.currency}</span>; }" },
    { name: "bilingual dynamic scale suffix suppresses reporting", code: "function Compact({ total, isAr, currency }: { total: number; isAr: boolean; currency: string }) { return <><span>{`${currency} ${(total / 1e6).toFixed(1)}${isAr ? ' مليون' : 'M'}`}</span><span>{`$${(total / 1e6).toFixed(1)}${isAr ? ' مليون' : 'M'}`}</span></>; }" },
    { name: "mutated alias, nested FX slash/rate concats, JSX comments, multiline FX JSX, numeric scale key", code: "const SYMBOLS = { USD: '$', SAR: 'SAR' }; const alias = SYMBOLS; alias.USD = 'pts'; const UNITS = { 0: 'M', 1: 'items' } as const; function F({ currency, rate, amount, code }: { currency: string; rate: number; amount: number; code: keyof typeof SYMBOLS }) { return <><span>{`${SYMBOLS[code]} ${amount.toFixed(2)}`}</span><span>{'EUR/' + (currency + (rate.toFixed(4) + ' / day'))}</span><span>{'1 USD = ' + (currency + (rate.toFixed(4) + ' / unit'))}</span><span>{'EUR/' + ('USD ' + rate.toFixed(4))}</span><span>{'1 USD = ' + ('SAR ' + rate.toFixed(4))}</span><span>{('EUR/' + `${currency} `) + rate.toFixed(4)}</span><span>1 USD = {/* rate */}SAR {rate.toFixed(4)}</span><span>\n  EUR/\n  {currency} {rate.toFixed(4)}\n</span><span>{`$${amount.toFixed(2)}${UNITS[0]}`}</span></>; }" },
    { name: "prefix dollar sign expression after a number", code: "const DOLLAR = '$'; const text = [`${share.toFixed(2)}${DOLLAR}${money(total)}`, `${count.toFixed(2)} ${isUsd ? '$' : '£'}${formatted}`];" },
    { name: "a code inside a longer word", code: "const text = `NOSAR ${x.toFixed(2)} SARJ`;" },
    { name: "a dollar sign that starts the next amount", code: "const text = `${share.toFixed(2)}$${money(total)}`;" },
    { name: "text grouped after toFixed", code: "const text = `$${total.toFixed(2).replace(GROUPS, ',')}`;" },
    { name: "a condition that is not shown", code: "const text = `$${total.toFixed(2) === '0.00' ? zero : money(total)}`;" },
    { name: "a JSX attribute", code: "const view = <Bar width={share.toFixed(2)} label='$' />;" },
    { name: "numeric addition", code: "const text = total.toFixed(2) + suffix;" },
    { name: "test file", filename: "src/total.test.tsx", code: "const text = `$${total.toFixed(2)}`;" },
    { name: "command line module", code: "import { argv } from 'node:process';\nconst text = `$${total.toFixed(2)}`;" },
    { name: "backend package", filename: "/srv/api/total.ts", code: "const text = `$${total.toFixed(2)}`;" },
  ],
  invalid: [
    { name: "template", code: "const text = `about $${(Math.round(total * 10) / 10).toFixed(2)}`;", errors },
    { name: "two amounts in one template", code: "const text = `$${low.toFixed(2)}–$${high.toFixed(2)}`;", errors: [...errors, ...errors] },
    { name: "currency code before", code: "const text = `SAR ${(fee + vat).toFixed(2)}`;", errors },
    { name: "currency after", code: "const text = [`${fee.toFixed(2)} SAR`, `${fee.toFixed(2)} ريال`];", errors: [...errors, ...errors] },
    { name: "one branch of a condition", code: "const text = `SAR ${hidden ? '••••' : total.toFixed(2)}`;", errors },
    { name: "optional call with a fallback", code: "const text = `$${total?.toFixed(2) ?? '0.00'}`;", errors },
    { name: "concatenation", code: "const text = ['Total $' + total.toFixed(2) + '.', total.toFixed(2) + ' SAR', 'SAR ' + (total.toFixed(2) + ' / mo')];", errors: [...errors, ...errors, ...errors] },
    { name: "concatenation after another value", code: "const text = name + ' $' + total!.toFixed(2);", errors },
    { name: "JSX text before", code: "const view = <b>Total: ${total.toFixed(2)}</b>;", errors },
    { name: "JSX text before a formatter's space", code: "const view = <b>SAR{' '}{total.toFixed(2)}</b>;", errors },
    { name: "a total after an equals sign", code: "const text = [`Total = SAR ${total.toFixed(2)}`, `Total = $${total.toFixed(2)}`];", errors: [...errors, ...errors] },
    { name: "USD amounts preceded by English words", code: "const text = [`Between $${min.toFixed(2)} and $${max.toFixed(2)}`, `Monthly limit $${total.toFixed(2)}`, `Paid in $${total.toFixed(2)}`, `Reduced by $${diff.toFixed(2)}`, `Save on $${total.toFixed(2)}`, `Select a package from Basic ($${total.toFixed(2)})`, `Delete from cart ($${total.toFixed(2)})`, `Show plans where price = $${total.toFixed(2)}`];", errors: [...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors] },
    { name: "JSX text after", code: "const view = <>{total.toFixed(2)} ر.س</>;", errors },
    { name: "JSX string expression", code: "const view = <b>{'$'}{total.toFixed(2)}</b>;", errors },
    { name: "plain module that imports React", filename: "/srv/web/total.ts", code: "import { useMemo } from 'react';\nconst text = `$${total.toFixed(2)}`;", errors },
    { name: "bilingual currency ternary after toFixed", code: "const text = `${each.toFixed(2)} ${lang === 'en' ? 'SAR' : 'ر.س'}`;", errors },
    { name: "currency identifier and constant binding beside toFixed", code: "const RIYAL = 'ريال'; const text = [`${total.toFixed(2)} ${currency}`, `${RIYAL} ${total.toFixed(2)}`, `${order.currency} ${total.toFixed(2)}`];", errors: [...errors, ...errors, ...errors] },
    { name: "JSX bilingual currency expression beside toFixed", code: "const view = <span>{total.toFixed(2)} {ar ? 'ريال' : 'SAR'}</span>;", errors },
    { name: "concatenation with bilingual currency expression", code: "const text = [total.toFixed(2) + ' ' + (ar ? 'ريال' : 'SAR'), total.toFixed(2) + ' ' + 'SAR', 'SAR' + ' ' + total.toFixed(2), 'Total: ' + currency + total.toFixed(2), `Total = ${currency} ${total.toFixed(2)}`, `Price / ${currency} ${total.toFixed(2)}`, `${order?.currency} ${total.toFixed(2)}`, `$${total.toFixed(2)}${isCompact ? 'M' : ''}`];", errors: [...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors] },
    { name: "lookup table with keyof typeof type query", code: "const UNITS = { ar: 'ريال', en: 'SAR' } as const; type Lang = keyof typeof UNITS; function Price({ amount, lang }: { amount: number; lang: Lang }) { return <span>{amount.toFixed(2)} {UNITS[lang]}</span>; }", errors },
    { name: "split left concats, JSX comment, for-of loop currency, numeric key, and aliased scale mutation", code: "const SCALE = { a: 'K', b: 'M' }; const sa = SCALE; sa.a = ''; const LABELS = { 0: 'SAR', 1: 'items' } as const; function G(amount: number, currency: string, currencies: string[], label: string, k: keyof typeof SCALE) { const out = ['$' + (' ' + amount.toFixed(2)), currency + (' ' + amount.toFixed(2)), (label + (currency + ' ')) + amount.toFixed(2), (label + ('SAR' + ' ')) + amount.toFixed(2), ('Total ' + ('= ' + '')) + currency + ' ' + amount.toFixed(2), 'Total' + (' = ' + currency + ' ' + amount.toFixed(2)), `${LABELS[0]} ${amount.toFixed(2)}`, `$${amount.toFixed(2)}${SCALE[k]}`]; for (const currency of currencies) { out.push(`${currency} ${amount.toFixed(2)}`); } return <><span>SAR {/* price */}{amount.toFixed(2)}</span>{out}</>; }", errors: [...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors, ...errors] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-fixed-point-currency"])).resolves.toBeGreaterThan(0);
});
