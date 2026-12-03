/**
 * @fileoverview no-hardcoded-model-id-list — a literal array of model ids is a second source of truth.
 *
 * A list such as `["gpt-5", "gpt-5-mini"]` in application code goes stale when the backend adds,
 * renames or retires a model. Fetch the list from the backend, or keep one catalog module and
 * exempt it with `allowedPaths`.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, matchesAnyPattern, scopedFilename } from "../utils/paths.js";
import { staticString } from "../utils/static-string.js";

const NAME = "no-hardcoded-model-id-list";
const DEFAULT_PREFIXES = ["gpt-", "claude-", "gemini-"] as const;

type Options = readonly [{ prefixes?: readonly string[]; minimumIds?: number; allowedPaths?: readonly string[] }];

export default defineRule({
  meta: {
    defaultOptions: [{ prefixes: [...DEFAULT_PREFIXES], minimumIds: 2, allowedPaths: [] }],
    type: "problem",
    docs: { description: "Do not hardcode a literal array of model ids.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        prefixes: {
          description: "Prefixes that mark a string as a model id.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
        minimumIds: {
          description: "How many model ids an array needs before it is reported.",
          type: "integer",
          minimum: 1,
        },
        allowedPaths: {
          description: "Glob patterns, relative to the working directory, of the catalog modules allowed to list model ids.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noModelIdList: "This array hardcodes {{count}} model ids, which goes stale when the backend adds or retires a model. Fetch the list from the backend or keep it in one catalog module.",
    },
  },
  createOnce(context) {
    let prefixes: readonly string[] = DEFAULT_PREFIXES;
    let minimum = 2;

    return {
      before() {
        const [options] = context.options as unknown as Options;
        prefixes = options.prefixes ?? DEFAULT_PREFIXES;
        minimum = options.minimumIds ?? 2;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return !matchesAnyPattern(scopedFilename(file).replace(/^\.\//u, ""), options.allowedPaths ?? []);
      },
      ArrayExpression(node: ESTree.ArrayExpression) {
        const count = node.elements.filter((element) => {
          const text = element === null || element.type === "SpreadElement" ? null : staticString(element);
          return text !== null && prefixes.some((prefix) => text.length > prefix.length && text.startsWith(prefix));
        }).length;
        if (count >= minimum) context.report({ node, messageId: "noModelIdList", data: { count: String(count) } });
      },
    };
  },
});
