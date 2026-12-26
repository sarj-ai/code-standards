// vitest: shared-module-graph
import { DIRECTIVE_NO_DUPLICATE_DISABLE_DOCUMENTATION } from "../../src/docs/directive-no-duplicate-disable.js";
import rule from "../../src/rules/directive-no-duplicate-disable.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();
const duplicateRule = (ruleId: string): { messageId: string; data: { ruleId: string } } => ({ messageId: "duplicateRule", data: { ruleId } });

const PUBLIC_EXAMPLE = DIRECTIVE_NO_DUPLICATE_DISABLE_DOCUMENTATION.examples[0];

RULE_TESTER.run("directive-no-duplicate-disable", rule, {
  valid: [
    "\n//eslint-disable-line\n",
    "\n/*eslint-disable-line*/\n",
    "\n/*eslint-disable no-undef*/\n//eslint-disable-line no-unused-vars\n//eslint-disable-next-line semi\n/*eslint-disable eqeqeq*/\n",
    "\n/*eslint-disable no-undef*/\n/*eslint-disable-line no-unused-vars*/\n/*eslint-disable-next-line semi*/\n/*eslint-disable eqeqeq*/\n",
    "\n/*oxlint-disable no-undef*/\n/*oxlint-enable no-undef*/\n//eslint-disable-line no-undef\n",
    {
      name: "already-fixed public example produces zero diagnostics",
      code: PUBLIC_EXAMPLE.fixedFiles[0].source,
    },
    {
      name: "re-disabling after an enable directive is not a duplicate",
      code: "/* eslint-disable no-console */\nconsole.log(1);\n/* eslint-enable no-console */\nconsole.log(2); // eslint-disable-line no-console\n",
    },
  ],
  invalid: [
    {
      code: "\n/*eslint-disable*/\n//eslint-disable-line\n",
      output: "\n/*eslint-disable*/\n\n",
      errors: [{ messageId: "duplicate", line: 3, column: 3, endLine: 3, endColumn: 22 }],
    },
    {
      code: "\n/*eslint-disable no-undef*/\n//eslint-disable-line no-undef\n",
      output: "\n/*eslint-disable no-undef*/\n\n",
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 23, endLine: 3, endColumn: 31 }],
    },
    {
      code: "\n/*eslint-disable no-undef*/\n/*eslint-disable-line no-undef*/\n",
      output: "\n/*eslint-disable no-undef*/\n\n",
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 23, endLine: 3, endColumn: 31 }],
    },
    {
      code: "\n/*eslint-disable no-undef*/\n//eslint-disable-next-line no-undef\n",
      output: "\n/*eslint-disable no-undef*/\n\n",
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 28, endLine: 3, endColumn: 36 }],
    },
    {
      code: "\n/*eslint-disable no-undef*/\n/*eslint-disable-next-line no-undef*/\n",
      output: "\n/*eslint-disable no-undef*/\n\n",
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 28, endLine: 3, endColumn: 36 }],
    },
    {
      name: "bails out when eslint-disable-next-line precedes own-line comment (line)",
      code: "\n//eslint-disable-next-line no-undef\n//eslint-disable-line no-undef\n",
      output: null,
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 23, endLine: 3, endColumn: 31 }],
    },
    {
      name: "bails out when eslint-disable-next-line precedes own-line comment (block)",
      code: "\n/*eslint-disable-next-line no-undef*/\n/*eslint-disable-line no-undef*/\n",
      output: null,
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 23, endLine: 3, endColumn: 31 }],
    },
    {
      name: "bails out when eslint-disable-next-line with description precedes own-line comment",
      code: "\n// eslint-disable-next-line no-undef -- description\n// eslint-disable-line no-undef -- description\n",
      output: null,
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 24, endLine: 3, endColumn: 32 }],
    },
    {
      name: "bails out when oxlint covers eslint (prefix compatibility)",
      code: "\n/*oxlint-disable no-undef*/\n//eslint-disable-line no-undef\n",
      output: null,
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 23 }],
    },
    {
      name: "fixes when eslint covers oxlint (prefix compatibility)",
      code: "\n/*eslint-disable no-undef*/\n//oxlint-disable-next-line no-undef\n",
      output: "\n/*eslint-disable no-undef*/\n\n",
      errors: [{ ...duplicateRule("no-undef"), line: 3, column: 28 }],
    },
    {
      name: "fixes own-line comment at EOF without trailing newline",
      code: "/*oxlint-disable*/\n/*oxlint-disable no-undef*/",
      output: "/*oxlint-disable*/\n",
      errors: [{ ...duplicateRule("no-undef"), line: 2, column: 18 }],
    },
    {
      name: "fixes the documented public trailing-comment example",
      code: PUBLIC_EXAMPLE.files[0].source,
      output: PUBLIC_EXAMPLE.fixedFiles[0].source,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes trailing disable-line covered by disable-next-line",
      code: "// eslint-disable-next-line no-console -- report output\nconsole.log(report); // eslint-disable-line no-console\n",
      output: "// eslint-disable-next-line no-console -- report output\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes trailing block disable-line on code line",
      code: "/* eslint-disable no-console */\nconsole.log(report); /* eslint-disable-line no-console */\n",
      output: "/* eslint-disable no-console */\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes subset removal of leading rule ID while keeping remaining rule and description",
      code: "/* eslint-disable no-undef */\n// eslint-disable-next-line no-undef, no-console -- mentions no-undef\nconsole.log(report);\n",
      output: "/* eslint-disable no-undef */\n// eslint-disable-next-line no-console -- mentions no-undef\nconsole.log(report);\n",
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "fixes subset removal of trailing rule ID while keeping remaining rule and description",
      code: "/* eslint-disable no-console */\n// eslint-disable-next-line no-undef, no-console -- keep reason\nconsole.log(report);\n",
      output: "/* eslint-disable no-console */\n// eslint-disable-next-line no-undef -- keep reason\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes subset removal of middle rule ID",
      code: "/* eslint-disable no-undef */\n// eslint-disable-next-line no-console, no-undef, eqeqeq -- keep\nconsole.log(report);\n",
      output: "/* eslint-disable no-undef */\n// eslint-disable-next-line no-console, eqeqeq -- keep\nconsole.log(report);\n",
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "groups multiple redundant rule IDs in one comment into a single edit",
      code: "/* eslint-disable no-undef, eqeqeq */\n// eslint-disable-next-line no-undef, no-console, eqeqeq, semi -- keep\nconsole.log(report);\n",
      output: "/* eslint-disable no-undef, eqeqeq */\n// eslint-disable-next-line no-console, semi -- keep\nconsole.log(report);\n",
      errors: [duplicateRule("no-undef"), duplicateRule("eqeqeq")],
    },
    {
      name: "deletes whole multi-rule comment when every rule ID is redundant",
      code: "/* eslint-disable no-undef, no-console */\nconsole.log(report); // eslint-disable-line no-undef, no-console\n",
      output: "/* eslint-disable no-undef, no-console */\nconsole.log(report);\n",
      errors: [duplicateRule("no-undef"), duplicateRule("no-console")],
    },
    {
      name: "removes repeated rule ID within the same comment",
      code: "// eslint-disable-next-line no-console, no-console -- keep\nconsole.log(report);\n",
      output: "// eslint-disable-next-line no-console -- keep\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "removes non-adjacent repeated rule ID within the same comment",
      code: "// eslint-disable-next-line @sarj/foo, @typescript-eslint/no-explicit-any, @sarj/foo -- keep\nconsole.log(report);\n",
      output: "// eslint-disable-next-line @sarj/foo, @typescript-eslint/no-explicit-any -- keep\nconsole.log(report);\n",
      errors: [duplicateRule("@sarj/foo")],
    },
    {
      name: "preserves tight comma and space-only separators in subset removal",
      code: "/* eslint-disable no-undef */\n/* eslint-disable a,no-undef,b */\n/* eslint-disable c no-undef d */\n",
      output: "/* eslint-disable no-undef */\n/* eslint-disable a,b */\n/* eslint-disable c d */\n",
      errors: [duplicateRule("no-undef"), duplicateRule("no-undef")],
    },
    {
      name: "strips only fixable rule ID when another duplicate in the same comment bails out",
      code: "/* eslint-disable no-undef */\n/* oxlint-disable no-console */\nconsole.log(report); // eslint-disable-line no-undef, no-console -- keep\n",
      output: "/* eslint-disable no-undef */\n/* oxlint-disable no-console */\nconsole.log(report); // eslint-disable-line no-console -- keep\n",
      errors: [duplicateRule("no-undef"), duplicateRule("no-console")],
    },
    {
      name: "fixes multiline own-line block comment while preserving physical line endings",
      code: "/* eslint-disable no-console */\n/* eslint-disable\n   no-console */\nconsole.log(report);\n",
      output: "/* eslint-disable no-console */\n\n\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes multiline block comment subset removal with CRLF",
      code: "/* eslint-disable no-undef */\r\n/* eslint-disable\r\n  no-undef,\r\n  no-console,\r\n  eqeqeq\r\n*/\r\n",
      output: "/* eslint-disable no-undef */\r\n/* eslint-disable\r\n  no-console,\r\n  eqeqeq\r\n*/\r\n",
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "preserves CRLF endings for own-line and trailing comment removals",
      code: "/* eslint-disable no-console */\r\n// eslint-disable-next-line no-console\r\nconsole.log(report); // eslint-disable-line no-console\r\n",
      output: "/* eslint-disable no-console */\r\n\r\nconsole.log(report);\r\n",
      errors: [duplicateRule("no-console"), duplicateRule("no-console")],
    },
    {
      name: "fixes trailing duplicate on a line whose string literal contains Unicode line separator",
      code: "/* eslint-disable no-console */\nconst sep = \"\u2028\"; console.log(sep); // eslint-disable-line no-console\n",
      output: "/* eslint-disable no-console */\nconst sep = \"\u2028\"; console.log(sep);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes closed block duplicate sharing the same matching enable",
      code: "/* eslint-disable no-console */\n/* eslint-disable no-console */\nconsole.log(report);\n/* eslint-enable no-console */\n",
      output: "/* eslint-disable no-console */\n\nconsole.log(report);\n/* eslint-enable no-console */\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes closed block duplicate inside blanket disable sharing the same blanket enable",
      code: "/* eslint-disable */\n/* eslint-disable no-console */\nconsole.log(report);\n/* eslint-enable */\n",
      output: "/* eslint-disable */\n\nconsole.log(report);\n/* eslint-enable */\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "fixes oxlint covering oxlint in subset removal and trailing deletion",
      code: "/* oxlint-disable no-console */\n// oxlint-disable-next-line no-console, no-undef -- keep\nconsole.log(report); // oxlint-disable-line no-console\n",
      output: "/* oxlint-disable no-console */\n// oxlint-disable-next-line no-undef -- keep\nconsole.log(report);\n",
      errors: [duplicateRule("no-console"), duplicateRule("no-console")],
    },
    {
      name: "fixes consecutive own-line duplicate directives without overlapping edits",
      code: "/* eslint-disable no-undef */\n// eslint-disable-line no-undef\n// eslint-disable-line no-undef\n",
      output: "/* eslint-disable no-undef */\n\n\n",
      errors: [duplicateRule("no-undef"), duplicateRule("no-undef")],
    },
    {
      name: "bails out when disable-next-line covers an unclosed block disable (span containment)",
      code: "// eslint-disable-next-line no-console\n/* eslint-disable no-console */\nconsole.log(report);\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when disable-next-line covers a block disable closed on a later line",
      code: "// eslint-disable-next-line no-console\n/* eslint-disable no-console */\nconsole.log(report);\n/* eslint-enable no-console */\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "keeps a duplicate that gives its own reason",
      code: "/* eslint-disable no-console */\nconsole.log(report); // eslint-disable-line no-console -- the CLI prints its report\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "never turns a rule-specific directive into a blanket one",
      code: "/* eslint-disable no-console */\nconsole.log(1); // eslint-disable-line no-console - prints\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "deletes a duplicate in one run when its reason stays in a directive that only loses a rule",
      code: "/* eslint-disable no-console */\nconsole.log(alert(1)); // eslint-disable-line no-console, no-alert -- CLI output\nconsole.log(2); // eslint-disable-line no-console -- CLI output\n",
      output: "/* eslint-disable no-console */\nconsole.log(alert(1)); // eslint-disable-line no-alert -- CLI output\nconsole.log(2);\n",
      errors: [duplicateRule("no-console"), duplicateRule("no-console")],
    },
    {
      name: "deletes a duplicate whose reason the earlier directive also gives",
      code: "/* eslint-disable no-console -- the CLI prints its report */\nconsole.log(report); // eslint-disable-line no-console --  the CLI prints its report\n",
      output: "/* eslint-disable no-console -- the CLI prints its report */\nconsole.log(report);\n",
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when covering block disable ends before the end of a disable-line",
      code: "/* eslint-disable no-console */\nconsole.log(1); /* eslint-enable no-console */ console.log(2); // eslint-disable-line no-console\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when oxlint-disable-next-line covers trailing eslint-disable-line",
      code: "// oxlint-disable-next-line no-console -- the CLI prints its report\nconsole.log(report); // eslint-disable-line no-console -- the CLI prints its report\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when removing a closed block duplicate inside a blanket disable would orphan its enable",
      code: "/* eslint-disable */\n/* eslint-disable no-console */\nconsole.log(report);\n/* eslint-enable no-console */\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when an intervening rule-specific enable re-enabled the rule inside a blanket disable",
      code: "/* eslint-disable */\n/* eslint-enable no-console */\n/* eslint-disable no-console */\nconsole.log(report);\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out when @ts-expect-error precedes an own-line duplicate comment",
      code: "/* eslint-disable no-undef */\n// @ts-expect-error -- legacy type mismatch\n// eslint-disable-line no-undef\nconst value: number = \"bad\";\n",
      output: null,
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "bails out when prettier-ignore precedes an own-line duplicate comment",
      code: "/* eslint-disable no-undef */\n// prettier-ignore\n// eslint-disable-line no-undef\nconst value = 1;\n",
      output: null,
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "bails out when oxlint-disable-next-line precedes an own-line duplicate comment",
      code: "// oxlint-disable-next-line no-undef\n// oxlint-disable-line no-undef\n",
      output: null,
      errors: [duplicateRule("no-undef")],
    },
    {
      name: "bails out on inline duplicate comment followed by code on the same line",
      code: "/* eslint-disable no-console */\n/* eslint-disable no-console */ console.log(report);\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out on own-line duplicate preceded by a Unicode line separator",
      code: "/* eslint-disable no-console */\u2028// eslint-disable-line no-console\n",
      output: null,
      errors: [duplicateRule("no-console")],
    },
    {
      name: "bails out on subset removal when rule list has a trailing comma",
      code: "/* eslint-disable no-undef */\n/* eslint-disable no-undef, no-console, */\n",
      output: null,
      errors: [duplicateRule("no-undef")],
    },
  ],
});
