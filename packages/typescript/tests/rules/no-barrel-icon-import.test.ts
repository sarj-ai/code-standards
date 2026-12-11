import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-barrel-icon-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noBarrelIconImport" }];

ruleTester().run("no-barrel-icon-import", rule, {
  valid: [
    { name: "named lucide-react import", code: "import { Search, User } from 'lucide-react';" },
    { name: "named hugeicons import", code: "import { Search01Icon } from '@hugeicons/core-free-icons';" },
    { name: "type-only namespace import", code: "import type * as Icons from 'lucide-react';" },
    { name: "namespace import from non-icon library", code: "import * as React from 'react';" },
  ],
  invalid: [
    { name: "namespace import from lucide-react", code: "import * as Icons from 'lucide-react';", errors: flagged },
    { name: "namespace import from @hugeicons/core-free-icons", code: "import * as Huge from '@hugeicons/core-free-icons';", errors: flagged },
    { name: "namespace import from @heroicons/react/24/outline", code: "import * as Hero from '@heroicons/react/24/outline';", errors: flagged },
    { name: "namespace import from react-icons/fi", code: "import * as Feather from 'react-icons/fi';", errors: flagged },
    { name: "namespace import from @tabler/icons-react", code: "import * as Tabler from '@tabler/icons-react';", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-barrel-icon-import"])).resolves.toBeGreaterThan(0);
});
