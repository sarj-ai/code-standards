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
    { name: "an exchange rate", code: "const text = [`1 USD = ${rate.toFixed(4)} SAR`, `1 USD = SAR ${rate.toFixed(4)}`, `1 ${code} = SAR ${rate.toFixed(4)}`, `EUR/USD ${rate.toFixed(4)}`, '1 USD = ' + (rate.toFixed(4) + ' SAR')];" },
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
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-fixed-point-currency"])).resolves.toBeGreaterThan(0);
});
