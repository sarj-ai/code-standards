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
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-hardcoded-model-id-list";
const DEFAULT_PREFIXES = [
  "gpt-", "claude-", "gemini-", "llama-", "llama3-", "deepseek-", "qwen", "mistral-", "grok-", "kimi-", "glm-",
] as const;

/** Files that legitimately list model ids: stories, mocks, fixtures, configuration, scripts and docs. */
const BUILT_IN_ALLOWED_PATHS = [
  "**/*.stories.*", "**/*.story.*", "**/__mocks__/**", "**/mocks/**", "**/*.mock.*", "**/__fixtures__/**", "**/fixtures/**",
  "**/*.config.*", "**/config/**", "**/configs/**", "**/scripts/**", "**/docs/**", "**/e2e/**",
] as const;
/** A model id carries a version (`gpt-5`, `claude-3-5-sonnet`) or a moving alias; `claude-code` and `gpt-ad-top` are not ids. */
const VERSION_LIKE = /\d|-(?:latest|preview)$/u;
const FILE_EXTENSION = /\.(?:[cm]?[jt]sx?|json|md|py|ya?ml|css)$/u;
/** The id inside a gateway id such as `openai/gpt-5`. */
const GATEWAY_PREFIX = /^[\w.-]+\//u;

function modelIdIn(node: ESTree.Node | null | undefined, prefixes: readonly string[]): boolean {
  if (node === null || node === undefined || node.type === "SpreadElement") return false;
  const text = staticString(node);
  if (text === null) return false;
  const id = text.replace(GATEWAY_PREFIX, "");
  return !id.includes("/") && !FILE_EXTENSION.test(id) && VERSION_LIKE.test(id) && prefixes.some((prefix) => id.length > prefix.length && id.startsWith(prefix));
}

/** Whether `.includes(...)` on this array sits in a JSX condition that the render rule already reports. */
function isJsxIncludesReceiver(node: ESTree.ArrayExpression): boolean {
  const member = node.parent;
  if (member?.type !== "MemberExpression" || member.object !== node || getPropertyName(member) !== "includes") return false;
  for (let parent: ESTree.Node | null | undefined = member.parent; parent !== null && parent !== undefined; parent = parent.parent) {
    if (parent.type === "JSXExpressionContainer") return true;
    if (parent.type === "ArrowFunctionExpression" || parent.type === "FunctionExpression") return false;
  }
  return false;
}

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
          description: "Prefixes that mark a string as a model id; the rest of the id must carry a digit or end in `-latest` or `-preview`.",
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
          description: "Glob patterns, relative to the working directory, of the catalog modules allowed to list model ids, added to the built-in exemptions (stories, mocks, fixtures, config, scripts, docs).",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noModelIdList: "This array hardcodes {{count}} model ids, which goes stale when the backend adds or retires a model. Fetch the list from the backend, or keep it in one catalog module and add that file to this rule's `allowedPaths` option.",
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
        const text = context.sourceCode.text;
        if (!prefixes.some((prefix) => text.includes(prefix))) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, text)) return false;
        return !matchesAnyPattern(scopedFilename(file).replace(/^\.\//u, ""), [...BUILT_IN_ALLOWED_PATHS, ...(options.allowedPaths ?? [])]);
      },
      ArrayExpression(node: ESTree.ArrayExpression) {
        if (isJsxIncludesReceiver(node)) return;
        const count = node.elements.filter((element) => {
          if (element?.type === "ObjectExpression") {
            return element.properties.some((property) => property.type === "Property" && modelIdIn(property.value, prefixes));
          }
          return modelIdIn(element, prefixes);
        }).length;
        if (count >= minimum) context.report({ node, messageId: "noModelIdList", data: { count: String(count) } });
      },
    };
  },
});
