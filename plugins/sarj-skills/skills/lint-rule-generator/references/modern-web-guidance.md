# Modern web guidance rule coverage

See the [complete source/task audit](../../../../../docs/audits/modern-web-guidance.json) and [conditional web review policy](../../web-guidance-review/references/review-policy.md). Source-semantics rules belong in Code Standards. Extension asset/tree checks would belong in Repo Standards when an extension project needs them; no blanket filename rules are introduced for ordinary web applications.

The [calibration report](../../../../../packages/standards/benchmarks/modern-web-guidance-20261110.json) records inspected findings, immutable replays, costs and limits.

The managed preset enables native jsx-a11y rules. It preserves dialog autofocus and contextual role workarounds. Native label association and required-ARIA checks are omitted after the frozen corpus exposed unresolved prop-forwarding and render-prop associations; verify the final DOM instead. Existing React, Unicorn, security and Sarj rules retain ownership of overlapping checks; the resource-hint rule fills the verified obsolete importance gap.

The new Oxlint rules are `no-invalid-web-resource-hints`, `no-password-get-form`, `no-blocked-input-paste`, `no-message-origin-string-matching` and `require-ime-safe-enter-handler`. Their source-owned documentation and executable examples define the exact scope. They preserve unknown spreads, runtime ownership and alternative implementations instead of guessing an autofix.

Stylelint checks selected CSS, allows Tailwind directives and future feature names, and skips build-time functions in media queries.

`@sarj/no-literal-color-outside-token` reports literal colors outside token definitions. To opt into Stylelint `--fix`, configure `[true, {"tokens": {"#fff": "--paper"}}]`. Map exact spellings only where the token has the intended value in every affected scope and theme. Unmapped colors stay visible.

`@sarj/no-modern-shorthand-reset` reports when `animation` resets `animation-timeline` or `animation-range*`, or `transition` resets `transition-behavior`. Within each block it checks order and importance, skips restored, initial or unresolved values, respects explicit `allow-discrete` and warns once per shorthand. Explain intentional resets in a Stylelint suppression. No autofix.

`property-no-vendor-prefix` replaces a `-webkit-` property with its standard form where Chrome 120, Safari 18 and Firefox 155 read it. It skips prefixes that Safari still needs or whose values differ (`user-select`, `text-size-adjust`, `box-decoration-break`, `mask-composite`) and every other vendor, because renaming a `-moz-` property would start applying it in Chrome. `@sarj/no-dead-vendor-property` covers what the upstream table misses: `-ms-`, `-o-` and `-khtml-` properties and `-webkit-overflow-scrolling`, which no supported browser reads. Both fix with `--fix`; a block that would become empty stays for the author.

Stylelint's own shorthand map does not include these modern resets. ESLint CSS's relative-font-units also flags valid mixed-unit functions for this policy. CSSicorn's broader state-inference rules and html-eslint's literal attribute checks were considered; the latter does not respect effective JSX spread ordering. The selected maintained checks plus narrow semantic extensions avoid replacing the existing Oxlint pipeline or duplicating its findings.
