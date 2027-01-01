/** @fileoverview no-insert-or-ignore — SQLite's `INSERT OR IGNORE` also skips a row that breaks NOT NULL or CHECK, without an error. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { createSqlListener } from "../utils/sql.js";

const NAME = "no-insert-or-ignore";

/** The statement up to its columns or rows. A quoted table name is blank here, and an unknown part may end the text. */
const INSERT_OR_IGNORE = /(?:^|[;)])\s*INSERT\s+OR\s+IGNORE\s+INTO\b\s*(?:[\w.`?[\]]+\s*)?(?:\(|(?:AS|SELECT|VALUES|WITH)\b|$)/iu;
const IGNORE = /\bIGNORE\b/iu;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Skip duplicates with `ON CONFLICT DO NOTHING`, not with `INSERT OR IGNORE`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      insertOrIgnore:
        "`INSERT OR IGNORE` also skips a row that breaks NOT NULL or CHECK, without an error, so a broken row looks like a duplicate. Write `INSERT INTO … ON CONFLICT DO NOTHING`, which skips duplicates only. Rows from a `SELECT` without `WHERE` also need `WHERE true`.",
    },
  },
  createOnce(context) {
    const listener = createSqlListener((sql, node) => {
      if (INSERT_OR_IGNORE.test(sql)) context.report({ node, messageId: "insertOrIgnore" });
    });
    return {
      ...listener,
      before() {
        listener.before();
        const { text } = context.sourceCode;
        const path = { filename: context.filename, cwd: context.cwd };
        return IGNORE.test(text) && !isTestFile(path, ["fixtureTree"]) && !isGeneratedFile(path, text);
      },
    };
  },
});
