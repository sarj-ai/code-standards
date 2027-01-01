/** @fileoverview require-jwt-lifetime — the documentation and executable examples of `@sarj/require-jwt-lifetime`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_JWT_LIFETIME_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require an expiration claim or a maximum token age when verifying or decrypting a JWT.",
  rationale: "JOSE validates exp when present but does not require it by default, so otherwise valid tokens without an expiration may remain accepted indefinitely.",
  remediation: "Set requiredClaims: ['exp'] or a finite maxTokenAge in jwtVerify or jwtDecrypt options. Keep issuer and audience checks appropriate to the protocol.",
  category: "security",
  references: [
    "https://github.com/panva/jose/blob/main/docs/jwt/verify/interfaces/JWTVerifyOptions.md",
    "https://github.com/panva/jose/blob/main/docs/jwt/decrypt/interfaces/JWTDecryptOptions.md",
  ],
  limitations: [
    "Checks calls to runtime ESM-import-proven jose jwtVerify and jwtDecrypt with absent/nullish options or a literal or single-assigned local options object lacking both lifetime controls. Aliased imports and namespace imports are resolved lexically.",
    "Opaque options and claim policies, argument expansion, custom verifiers, generated files and tests are excluded. An application that intentionally enforces lifetime outside JOSE can document that contract with a rule exception.",
  ],
  examples: [
    { id: "optional-expiration", scenarioId: "verify", title: "A signature alone does not require expiration", outcome: "match", files: [{ path: "auth.ts", source: "import { jwtVerify } from 'jose'; async function verify(token, key) { const { payload } = await jwtVerify(token, key); return payload; }" }], focusPath: "auth.ts", expectedCount: 1, public: true },
    { id: "required-expiration", scenarioId: "verify", title: "Require the expiration claim", outcome: "no-match", files: [{ path: "auth.ts", source: "import { jwtVerify } from 'jose'; function verify(token, key) { return jwtVerify(token, key, { requiredClaims: ['exp'] }); }" }], focusPath: "auth.ts", expectedCount: 0, public: true },
    { id: "decrypt-without-expiration", scenarioId: "decrypt", title: "jwtDecrypt also accepts tokens without exp unless required", outcome: "match", files: [{ path: "decrypt.ts", source: "import { jwtDecrypt } from 'jose'; async function read(token, key) { const { payload } = await jwtDecrypt(token, key, { issuer: 'app' }); return payload; }" }], focusPath: "decrypt.ts", expectedCount: 1, public: true },
    { id: "decrypt-with-expiration", scenarioId: "decrypt", title: "Require exp or maxTokenAge on jwtDecrypt", outcome: "no-match", files: [{ path: "decrypt.ts", source: "import { jwtDecrypt } from 'jose'; function read(token, key) { return jwtDecrypt(token, key, { issuer: 'app', requiredClaims: ['exp'] }); }" }], focusPath: "decrypt.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
