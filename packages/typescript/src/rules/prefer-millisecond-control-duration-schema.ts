/**
 * @fileoverview prefer-millisecond-control-duration-schema — second-granularity control fields make application API timing imprecise.
 *
 * Port of the 18.x `prefer-millisecond-control-duration-schema` rule.
 * The rule is untyped, so the port covers all of it.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/prefer-millisecond-control-duration-schema.test.ts
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { zodNumberKeys } from "./_zod-schema.js";

const NAME = "prefer-millisecond-control-duration-schema";

const CONTROL_SECONDS_RE =
  /(?:^|_)(?:timeout|delay|interval|backoff|ttl|lease|heartbeat|debounce|throttle)_seconds$/i;
const CONTROL_SECONDS_CAMEL_RE =
  /(?:timeout|delay|interval|backoff|ttl|lease|heartbeat|debounce|throttle)Seconds$/i;
export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Require application-owned Zod control-duration fields to use millisecond granularity.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferMilliseconds:
        "Zod control-duration field `{{name}}` uses seconds; define the owning API contract in milliseconds with an `Ms`/`_ms` suffix.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, context.sourceCode.text) || isTestFile(file, ["fixtureTree"])) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        for (const key of zodNumberKeys(node, context.sourceCode)) {
          if (!CONTROL_SECONDS_RE.test(key.name) && !CONTROL_SECONDS_CAMEL_RE.test(key.name)) continue;
          context.report({ node: key, messageId: "preferMilliseconds", data: { name: key.name } });
        }
      },
    };
  },
});
