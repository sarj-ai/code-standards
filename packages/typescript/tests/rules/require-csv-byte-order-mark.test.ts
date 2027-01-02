import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-csv-byte-order-mark.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const errors = [{ messageId: "missingMark" }];
const SAVE = "link.href = URL.createObjectURL(blob); link.download = 'calls.csv';";
const TYPE = "{ type: 'text/csv;charset=utf-8' }";
const HEADERS = "{ headers: { 'Content-Disposition': `attachment; filename=\"${id}.csv\"`, 'Content-Type': 'text/csv; charset=utf-8' } }";

ruleTester({ lang: "ts" }).run("require-csv-byte-order-mark", rule, withDefaults({ filename: "src/export.ts" }, {
  valid: [
    { name: "escaped mark", code: `const blob = new Blob([\`\\uFEFF\${rows.map(line).join('\\n')}\`], ${TYPE}); ${SAVE}` },
    { name: "escaped code point", code: `const blob = new Blob(['\\u{FEFF}', rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "the character itself", code: `const blob = new Blob(['\uFEFF', rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "the bytes", code: `const blob = new Blob([new Uint8Array([0xEF, 0xBB, 0xBF]), rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "an imported mark", code: `import { UTF8_BOM } from './csv'; const blob = new Blob([UTF8_BOM + rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a helper that adds the mark", code: `import { withBom } from './csv'; const blob = new Blob([withBom(rows.map(line).join('\\n'))], ${TYPE}); ${SAVE}` },
    { name: "text from another file", code: `import { callsCsv } from './csv'; const csv = callsCsv(rows); const blob = new Blob([csv], ${TYPE}); ${SAVE}` },
    { name: "text from a parameter", code: `function save(csv: string) { const blob = new Blob([csv], ${TYPE}); ${SAVE} }` },
    { name: "text from the server", code: `async function save() { const csv = await response.text(); const blob = new Blob([csv], ${TYPE}); ${SAVE} }` },
    { name: "a list from another file", code: `import { csvLines } from './csv'; const blob = new Blob([csvLines(rows).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a text from another file before a footer", code: `import { callsCsv } from './csv'; const blob = new Blob([[callsCsv(rows), 'end'].join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "fixed ASCII text", code: `const blob = new Blob(['name,phone\\n'], ${TYPE}); ${SAVE}` },
    { name: "a fixed template from a list", code: `const HEADERS = ['name', 'phone']; const ROWS = [['Ali', '0500000000']]; const blob = new Blob([[HEADERS.join(','), ...ROWS.map((row) => row.join(','))].join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "fixed headers as const", code: `const HEADERS = ['name', 'phone'] as const; const blob = new Blob([HEADERS.join(',')], ${TYPE}); ${SAVE}` },
    { name: "fixed objects", code: `const ROWS = [{ name: 'Ali', phone: '05' }]; const blob = new Blob([ROWS.map((row) => \`\${row.name},\${row.phone}\`).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a fixed template from a helper", code: `function templateCsv() { return ['name', 'phone'].join(',') + '\\n'; } new Response(templateCsv(), ${HEADERS});` },
    { name: "a start added through a cast", code: `import { START } from './csv'; const lines = rows.map(line); (lines as string[]).splice(0, 0, START); const blob = new Blob([lines.join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a blob that is only shown", code: `const blob = new Blob([rows.map(line).join('\\n')], ${TYPE}); frame.src = URL.createObjectURL(blob);` },
    { name: "a fixed header and example", code: `const HEADER = 'name,phone\\n'; let csv = HEADER + 'Ali,0500000000'; const blob = new Blob([csv], ${TYPE}); ${SAVE}` },
    { name: "an upload beside an unrelated download", code: `const body = new Blob([rows.map(line).join('\\n')], ${TYPE}); await fetch(url, { body, method: 'PUT' }); link.download = 'guide.pdf';` },
    { name: "text from another file pushed to a list", code: `import { callsCsv } from './csv'; const parts: string[] = []; parts.push(callsCsv(rows)); parts.push('end'); const blob = new Blob([parts.join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a start from another file added to a list", code: `import { START } from './csv'; const lines = rows.map(line); lines.unshift(START); const blob = new Blob([lines.join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a first line that is replaced", code: `import { START } from './csv'; const lines = rows.map(line); lines[0] = START + lines[0]; const blob = new Blob([lines.join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a start read from an object", code: `import { CSV } from './csv'; const blob = new Blob([[CSV.start, rows.map(line).join('\\n')].join('')], ${TYPE}); ${SAVE}` },
    { name: "an inline response for a file with attachment in its name", code: "new Response(rows.map(line).join('\\n'), { headers: { 'content-disposition': 'inline; filename=attachments.csv', 'content-type': 'text/csv' } });" },
    { name: "a type that a spread may replace", code: `const blob = new Blob([rows.map(line).join('\\n')], { type: 'text/csv', ...options }); ${SAVE}` },
    { name: "a helper that returns early from a loop", code: `function csvOf(rows) { for (const row of rows) if (row.ready) return row.csv; return rows.map(line).join('\\n'); } new Response(csvOf(rows), ${HEADERS});` },
    { name: "an upload", code: `const file = new Blob([rows.map(line).join('\\n')], ${TYPE}); await fetch(url, { method: 'PUT', body: file });` },
    { name: "another encoding", code: `const blob = new Blob([rows.map(line).join('\\n')], { type: 'text/csv;charset=windows-1256' }); ${SAVE}` },
    { name: "another type", code: `const kinds = ['text/csv']; const blob = new Blob([rows.map(line).join('\\n')], { type: 'text/plain' }); ${SAVE}` },
    { name: "another class called Blob", code: `import { Blob } from './blob'; const blob = new Blob([rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
    { name: "a response for a program", code: "new Response(rows.map(line).join('\\n'), { headers: { 'content-type': 'text/csv' } });" },
    { name: "a response shown in the page", code: "new Response(rows.map(line).join('\\n'), { headers: { 'content-disposition': 'inline', 'content-type': 'text/csv' } });" },
    { name: "a response from another file", code: `import { callsCsv } from './csv'; new Response(callsCsv(rows), ${HEADERS});` },
    { name: "a helper with an early exit", code: `function csvOf(rows) { if (rows.length === 0) return ready; return rows.map(line).join('\\n'); } new Response(csvOf(rows), ${HEADERS});` },
    { name: "a text that is replaced", code: `let csv = 'name\\n'; csv = finish(csv); const blob = new Blob([csv], ${TYPE}); ${SAVE}` },
    { name: "test file", filename: "src/export.test.ts", code: `const blob = new Blob([rows.map(line).join('\\n')], ${TYPE}); ${SAVE}` },
  ],
  invalid: [
    { name: "setAttribute", code: `const blob = new Blob([rows.map(line).join('\\n')], ${TYPE}); link.href = URL.createObjectURL(blob); link.setAttribute('download', 'calls.csv');`, errors },
    { name: "a fixed header in a template", code: `const head = 'name,city'; const blob = new Blob([\`\${head}\\n\${rows.map(line).join('\\n')}\`], ${TYPE}); ${SAVE}`, errors },
    { name: "a fixed header as its own part", code: `const blob = new Blob(['name,city\\n', ...rows.map(line)], ${TYPE}); ${SAVE}`, errors },
    { name: "rows as parts", code: `const blob = new Blob([...rows.map(line)], ${TYPE}); ${SAVE}`, errors },
    { name: "cells in a template", code: `let csv = ''; for (const row of rows) csv += \`\${row.name},\${row.city}\\n\`; const blob = new Blob([csv], ${TYPE}); ${SAVE}`, errors },
    { name: "text that grows in a callback", code: `let csv = 'name\\n'; rows.forEach((row) => { csv += \`\${row.name},\${row.city}\\n\`; }); const blob = new Blob([csv], ${TYPE}); ${SAVE}`, errors },
    { name: "rows from a promise", code: `fetchRows().then((rows) => { const blob = new Blob([rows.flatMap((row) => row.name + ',' + row.city).filter(Boolean).join('\\n')], ${TYPE}); ${SAVE} });`, errors },
    { name: "a helper that returns nothing for an empty list", code: `function csvOf(rows) { if (rows.length === 0) return ''; return rows.map(line).join('\\n'); } const blob = new Blob([csvOf(calls)], ${TYPE}); ${SAVE}`, errors },
    { name: "a long sum", code: `const blob = new Blob([rows.map(line).join('') + a + b + c + d + e + f + g + h + i + j + k + l + m], ${TYPE}); ${SAVE}`, errors },
    { name: "a sum of 1,500 terms", code: `const blob = new Blob([rows.map(line).join('') + ${Array.from({ length: 1500 }, () => "'a'").join(" + ")}], ${TYPE}); ${SAVE}`, errors },
    { name: "fixed Arabic rows", code: `const ROWS = [['سارة', 'الرياض']]; const blob = new Blob([ROWS.map((row) => row.join(',')).join('\\n')], ${TYPE}); ${SAVE}`, errors },
    { name: "joined rows", code: `const csv = rows.map((row) => row.join(',')).join('\\n'); const blob = new Blob([csv], ${TYPE}); ${SAVE}`, errors },
    { name: "a list that grows", code: `const lines = [header.join(',')]; lines.push('x'); const csv = lines.join('\\n'); const blob = new Blob([csv], { type: 'text/csv' }); ${SAVE}`, errors },
    { name: "an empty list that grows", code: `const lines: string[] = []; for (const row of rows) lines.push(row.join(',')); const blob = new Blob([lines.join('\\n')], { type: 'text/csv' }); ${SAVE}`, errors },
    { name: "a header and rows", code: `const header = 'name,city\\n'; const blob = new Blob([header + rows.map(line).join('\\n')], { type: 'text/csv' }); ${SAVE}`, errors },
    { name: "an empty start", code: `const blob = new Blob(['' + rows.map(line).join('\\n')], { type: 'text/csv' }); ${SAVE}`, errors },
    { name: "a template", code: `const blob = new Blob([\`\${rows.map(line).join('\\n')}\\n\`], ${TYPE}); ${SAVE}`, errors },
    { name: "text that grows", code: `let csv = 'name\\n'; for (const row of rows) csv += row.name; const blob = new Blob([csv], ${TYPE}); ${SAVE}`, errors },
    { name: "text that starts empty and grows", code: `let csv = ''; csv += header.map(quote).join(',') + '\\n'; const blob = new Blob([csv], ${TYPE}); ${SAVE}`, errors },
    { name: "a helper in the file", code: `function csvOf(rows) { const lines = rows.map(line); return lines.join('\\n'); } const blob = new Blob([csvOf(calls)], ${TYPE}); ${SAVE}`, errors },
    { name: "fixed Arabic text", code: `const blob = new Blob(['الاسم,الجوال\\n'], ${TYPE}); ${SAVE}`, errors },
    { name: "a header with a spread", code: `const blob = new Blob([[...['name,city'], ...rows].join('\\n').trim()], ${TYPE}); ${SAVE}`, errors },
    { name: "a link in JSX", filename: "src/export.tsx", code: `const url = URL.createObjectURL(new Blob([rows.map(line).join('\\n')], ${TYPE})); const view = <a download="calls.csv" href={url} />;`, errors },
    { name: "a response", code: `const csv = [header, ...rows].map(line).join('\\n'); new Response(csv, ${HEADERS});`, errors },
    { name: "a Next response with Headers", code: "new NextResponse(rows.map(line).join('\\n'), { headers: new Headers({ ...NO_STORE, 'content-disposition': 'attachment; filename=calls.csv', 'content-type': 'text/csv' }) });", errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-csv-byte-order-mark"])).resolves.toBeGreaterThan(0);
});
