/**
 * @fileoverview require-analytics-position-context — a list position needs the page it is relative to.
 *
 * A `position`, `index` or `rank` property is only comparable across events when the page or
 * offset it counts from is also sent; otherwise position 3 on page 1 and on page 9 collapse
 * into one bucket.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { analyticsProps, compileAnalyticsCallees, DEFAULT_ANALYTICS_CALLEES, namedProps } from "./_analytics-props.js";

const NAME = "require-analytics-position-context";
const POSITION_KEY = /^(?:position|index|rank)$|_(?:position|index|rank)$/u;
/** Positions inside a wizard, tab strip, scroll area or carousel are not list positions. */
const NOT_A_LIST = /^(?:step|tab|scroll|slide|carousel|caret|cursor|stage|wizard|section|column|z)_/u;
const PAGE_CONTEXT_KEYS: ReadonlySet<string> = new Set([
  "page", "pagenumber", "pagenum", "pageno", "pageindex", "currentpage", "offset", "pageoffset", "cursor", "pagecursor", "nextcursor", "pagetoken", "isfirstpage", "firstpage",
]);
/** Page keys that only count when they hold a number, so `page: "settings"` does not qualify. */
const NUMERIC_PAGE_KEYS: ReadonlySet<string> = new Set(["page", "currentpage", "pagenumber", "pagenum", "pageno"]);

function isNonNumericLiteral(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type === "Literal") return typeof node.value !== "number" && typeof node.value !== "bigint";
  return node.type === "TemplateLiteral" || node.type === "ObjectExpression" || node.type === "ArrayExpression";
}

type Options = readonly [{ callees?: string }];

export default defineRule({
  meta: {
    defaultOptions: [{ callees: DEFAULT_ANALYTICS_CALLEES }],
    type: "problem",
    docs: { description: "Require a page, offset or first-page property beside an analytics position.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        callees: {
          description: "Regular expression matched against the callee name of an analytics call (a function name, or the property of a member call).",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      requirePageContext: "`{{key}}` is only comparable when the page it counts from is sent too. Add a page, offset or is_first_page property to this event.",
    },
  },
  createOnce(context) {
    let callees = compileAnalyticsCallees(undefined);

    return {
      before() {
        const [options] = context.options as unknown as Options;
        callees = compileAnalyticsCallees(options.callees);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        const objects = analyticsProps(node, callees);
        if (objects.length === 0 || objects.some((object) => object.properties.some((property) => property.type === "SpreadElement"))) return;
        const entries = objects.flatMap((object) => namedProps(object));
        const hasPageContext = entries.some(({ key, property }) => {
          const normalized = key.replaceAll("_", "").toLowerCase();
          return PAGE_CONTEXT_KEYS.has(normalized) && !(NUMERIC_PAGE_KEYS.has(normalized) && isNonNumericLiteral(property.value));
        });
        if (hasPageContext) return;
        for (const { property, key } of entries) {
          if (POSITION_KEY.test(key) && !NOT_A_LIST.test(key) && !isNonNumericLiteral(property.value)) {
            context.report({ node: property, messageId: "requirePageContext", data: { key } });
          }
        }
      },
    };
  },
});
