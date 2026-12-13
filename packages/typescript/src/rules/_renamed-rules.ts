/**
 * @fileoverview _renamed-rules — every rule this plugin has renamed, old name to new; the old names no longer resolve, so this map is what says what to write instead.
 *
 * `code-standards maintain sync-ledger` turns each entry into the consumer-facing ledger row.
 *
 */

export const RENAMED_RULES = {
  "no-type-member-comment-wall": "no-declaration-comment-wall",
  "directive-disable-enable-pair": "directive-no-use",
  "directive-no-aggregating-enable": "directive-no-use",
  "directive-no-unused-enable": "directive-no-use",
  "jsdoc-restates-signature": "no-restated-jsdoc",
  "zod-naming-convention": "require-pascal-case-zod-schema-name",
  "require-interface-for-exported-class": "require-port-for-service",
  "require-interface-for-injected-service": "require-port-for-service",
  "strict-test-assertions": "prefer-whole-object-assertion",
  "trailing-value-narration": "no-trailing-value-narration",
  "no-unvalidated-json-response-cast": "prefer-schema-for-api-payload",
  "test-phase-label-comment": "no-test-comments",
} as const;

export type RenamedFrom = keyof typeof RENAMED_RULES;
export type RenamedTo = (typeof RENAMED_RULES)[RenamedFrom];
