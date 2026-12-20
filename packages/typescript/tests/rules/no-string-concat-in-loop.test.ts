// vitest: shared-module-graph
import rule from "../../src/rules/no-string-concat-in-loop.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

const JOIN_FRAGMENTS_EXAMPLE =
  'const parts = []; for (const item of items) { parts.push(item); } const output = parts.join("");';
const REBUILD_STRING_EXAMPLE = "let output = ''; for (const item of items) { output = `${output}${item}`; }";

RULE_TESTER.run("no-string-concat-in-loop", rule, {
  valid: [
    {
      name: "does not call an append before break repeated accumulation",
      code: "let text = ''; for (const item of items) { if (item.ok) { text += item.name; break; } }",
    },
    {
      name: "does not repeat an append before return",
      code: "function f(items) { let text = ''; for (const item of items) { text += item.name; return text; } }",
    },
    {
      name: "does not repeat an append before throw",
      code: "let text = ''; for (const item of items) { text += item.name; throw new Error(text); }",
    },
    {
      name: "does not execute stored arrow callbacks in the enclosing loop",
      code: "let text = ''; for (const item of items) { callbacks.push(() => { text += item; }); }",
    },
    {
      name: "does not execute nested function declarations",
      code: "let text = ''; for (const item of items) { function later() { text += item; } }",
    },
    {
      name: "does not cross a deferred callback inside forEach",
      code: "let text = ''; items.forEach(item => { callbacks.push(function () { text += item; }); });",
    },
    {
      name: "ignores numeric reduce accumulation",
      code: "const total = values.reduce((sum, value) => sum + value, 0);",
    },
    {
      name: "ignores reduce without an explicit string seed",
      code: "const text = values.reduce((text, value) => text + value);",
    },
    {
      name: "ignores a string-seeded non-concatenating reduce",
      code: "const text = values.reduce((_text, value) => String(value), '');",
    },
    {
      name: "allows a statically tiny string reduce",
      code: "const text = ['a', 'b'].reduce((text, value) => text + value, '');",
    },
    {
      name: "ignores generated files",
      code: `
        let text = "";
        for (const chunk of chunks) {
          text += chunk;
        }
      `,
      filename: "/repo/src/openapi-gen/requests/core/serverSentEvents.gen.ts",
    },
    {
      name: "allows collecting parts and joining after the loop",
      code: JOIN_FRAGMENTS_EXAMPLE,
    },
    {
      name: "allows a statically tiny loop",
      code: "let token = ''; for (let i = 0; i < 6; i++) { token += alphabet[i]; }",
    },
    {
      name: "ignores numeric accumulators",
      code: `
        let total = 0;
        for (let i = 0; i < n; i++) {
          total += i;
        }
      `,
    },
    {
      name: "ignores numeric accumulators in while loops",
      code: `
        let total = 0;
        while (total < 100) {
          total += 1;
        }
      `,
    },
    {
      name: "ignores string appends outside loops",
      code: `
        let s = "";
        s += "hello";
        s += "world";
      `,
    },
    {
      name: "ignores declarations without an initializer",
      code: `
        for (let i = 0; i < n; i++) {
          let chunk;
          chunk += compute(i);
        }
      `,
    },
    {
      name: "ignores parameters because their runtime type is unknown",
      code: `
        function build(acc) {
          for (let i = 0; i < n; i++) {
            acc += items[i];
          }
          return acc;
        }
      `,
    },

    {
      code: `
        let s = "";
        for (let i = 0; i < n; i += 1) {
          void i;
        }
      `,
    },
    {
      name: "ignores non-literal initializers because their type is unknown",
      code: `
        let s = makeString();
        for (let i = 0; i < n; i++) {
          s += items[i];
        }
      `,
    },

    {
      code: `
        let s = "";
        for (let i = 0; i < n; i++) {
          s = items[i];
        }
      `,
    },
    {
      name: "ignores longhand assignment when the target is absent from the sum",
      code: `
        let s = "";
        for (let i = 0; i < n; i++) {
          s = a + b;
        }
      `,
    },
    {
      name: "allows a template reset that does not read the target",
      code: `
        let output = "";
        for (const item of items) {
          output = \`\${item}\`;
        }
      `,
    },
    {
      name: "allows a fresh per-iteration accumulator collected for a final join",
      code: `
        const textParts = [];
        for (const node of children) {
          if (isSection(node)) {
            let sectionText = \`## \${node.title}\`;
            if (node.body) {
              sectionText += \`\\n\${node.body}\\n\`;
            }
            textParts.push(sectionText);
          }
        }
        return textParts.join("\\n\\n");
      `,
    },
    {
      name: "allows an accumulator declared in the current loop body",
      code: `
        for (const item of items) {
          let line = "";
          line += item.a;
          line += item.b;
          out.push(line);
        }
      `,
    },

    {
      code: `
        while (queue.length) {
          let s = "";
          s += queue.pop();
          out.push(s);
        }
      `,
    },

    {
      code: `
        for (const row of rows) {
          for (const cell of row) {
            let s = "";
            s += cell;
            out.push(s);
          }
        }
      `,
    },
    {
      name: "allows longhand accumulation on a fresh per-iteration variable",
      code: `
        for (const item of items) {
          let s = "";
          s = s + item;
          out.push(s);
        }
      `,
    },
    {
      name: "ignores unresolved variables because their type is unknown",
      code: `
        for (const item of items) {
          output += item;
        }
      `,
    },
    {
      name: "ignores variables with conflicting redeclarations",
      code: `
        var output = "";
        var output = makeOutput();
        for (const item of items) {
          output += item;
        }
      `,
    },
    {
      name: "ignores member assignments because they are not local variables",
      code: `
        const state = { output: "" };
        for (const item of items) {
          state.output += item;
        }
      `,
    },
    {
      name: "ignores assignments in a loop condition",
      code: `
        let output = "";
        while ((output += next()) !== "done") {
          consume(output);
        }
      `,
    },
  ],
  invalid: [
    {
      name: "retains reverse accumulation order",
      code: "export function render() { let output = 'prefix'; for (const item of ['a', 'b']) { output = item + output; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains authored template separators",
      code: "export function render() { let output = 'prefix'; for (const item of ['a', 'b']) { output = `${output}-${item}`; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "preserves longhand append",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { output = output + item; } return output; }",
      output:
        "export function render() { const output = ['', 'a', 'b'].join(\"\"); return output; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "preserves template append",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { output = `${output}${item}`; } return output; }",
      output:
        "export function render() { const output = ['', 'a', 'b'].join(\"\"); return output; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "preserves unbraced append",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) output += item; return output; }",
      output:
        "export function render() { const output = ['', 'a', 'b'].join(\"\"); return output; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 1",
      code: "export function render() { let output = ''; for (const item of ['a', read()]) { output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 2",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { observe(output); output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 3",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { output += item; if (item) break; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 4",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { output += item; /* keep */ } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 5",
      code: "import './patch-array.js'; export function render() { let output = ''; for (const item of ['a', 'b']) { output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 6",
      code: "export function render(value: string) { let output = ''; for (const item of ['a', 'b']) { output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 7",
      code: "export function render() { let output: 'a' = ''; for (const item of ['a', 'b']) { output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "retains unsupported boundary 8",
      code: "export function render() { let output = ''; for (const item of ['a', 2]) { output += item; } return output; }",
      output: null,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "applies the source-owned exact correction",
      code: "export function render() { let output = ''; for (const item of ['a', 'b']) { output += item; } return output; }",
      output:
        "export function render() { const output = ['', 'a', 'b'].join(\"\"); return output; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "a switch break does not terminate the loop",
      code: "let text = ''; for (const item of items) { switch (item.kind) { case 'a': { text += item.name; break; } } }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "a forEach return does not terminate iteration",
      code: "let text = ''; items.forEach(item => { text += item.name; return; });",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "a caught throw can continue the loop",
      code: "let text = ''; for (const item of items) { try { text += item.name; throw new Error(); } catch {} }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports a string-seeded reduce accumulator",
      code: "const text = values.reduce((text, value) => text + value.content, '');",
      errors: [{ messageId: "noStringReduce" }],
    },
    {
      name: "reports a block-bodied string-seeded reduce accumulator",
      code: "const text = values.reduce(function (text, value) { return `${text}${value}`; }, ``);",
      errors: [{ messageId: "noStringReduce" }],
    },
    {
      name: "reports a string initialized from TemplateStringsArray",
      code: "function sql(strings: TemplateStringsArray, ...values: unknown[]) { let q = strings[0]; for (const value of values) { q += String(value); } return q; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports an outer string accumulated by forEach",
      code: "let csv = ''; rows.forEach((row) => { csv += `${row.id}\n`; });",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports a template-literal rebuild in a loop",
      code: REBUILD_STRING_EXAMPLE,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports a prefixed template-literal rebuild in a loop",
      code: "let output = ''; for (const item of items) { output = `${prefix}${output}${item}`; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports an outer accumulator once when one loop appends in several branches",
      code: "function f(str) { let result = ''; for (const chr of str) { if (ok(chr)) { result += chr; } else { result += '%'; result += hex(chr); } } return result; }",
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports two accumulators separately within one loop",
      code: "function f(xs) { let a = ''; let b = ''; for (const x of xs) { a += x; b += x; } return a + b; }",
      errors: [
        { messageId: "noStringConcatInLoop" },
        { messageId: "noStringConcatInLoop" },
      ],
    },
    {
      name: "reports the same accumulator once in each sibling loop",
      code: "function f(xs, ys) { let s = ''; for (const x of xs) { s += x; } for (const y of ys) { s += y; } return s; }",
      errors: [
        { messageId: "noStringConcatInLoop" },
        { messageId: "noStringConcatInLoop" },
      ],
    },
    {
      name: "reports compound accumulation from an empty string",
      code: `
        let s = "";
        for (let i = 0; i < n; i++) {
          s += items[i];
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports compound accumulation from a non-empty string",
      code: `
        let out = "prefix:";
        for (const item of items) {
          out += item;
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = \`\`;
        for (const key in obj) {
          s += key;
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = "";
        while (hasNext()) {
          s += next();
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = "";
        do {
          s += next();
        } while (hasNext());
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = "";
        function build() {
          for (let i = 0; i < n; i++) {
            s += items[i];
          }
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let csv = '';
        for (let i = 0; i < rows.length; i++) {
          csv += rows[i];
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports longhand accumulation",
      code: `
        let s = "";
        for (let i = 0; i < n; i++) {
          s = s + items[i];
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = "";
        for (const item of items) {
          s = item + s;
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        let s = "";
        for (let i = 0; i < n; i++) {
          s = s + items[i] + ",";
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports accumulation into a variable declared outside the loop",
      code: `
        let sectionText = "";
        for (const node of children) {
          if (node.body) {
            sectionText += \`\\n\${node.body}\\n\`;
          }
        }
        return sectionText;
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        for (const row of rows) {
          let s = "";
          for (const cell of row) {
            s += cell;
          }
          out.push(s);
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },

    {
      code: `
        for (let i = 0, s = ""; i < n; i++) {
          s += items[i];
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports string.concat accumulation in a loop",
      code: `
        let out = "";
        for (const chunk of chunks) {
          out = out.concat(chunk);
        }
      `,
      errors: [{ messageId: "noStringConcatInLoop" }],
    },
    {
      name: "reports reduceRight string accumulation",
      code: "const text = values.reduceRight((acc, value) => acc + value, '');",
      errors: [{ messageId: "noStringReduce" }],
    },
    {
      name: "reports reduce using string.concat",
      code: "const text = values.reduce((acc, value) => acc.concat(value), '');",
      errors: [{ messageId: "noStringReduce" }],
    },
  ],
});
