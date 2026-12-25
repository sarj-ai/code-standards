/** @fileoverview no-router-refresh-after-revalidating-action — the documentation and executable examples of `@sarj/no-router-refresh-after-revalidating-action`. */

import type { RuleDocumentation } from "../documentation.js";

const ACTION = '"use server";\nimport { revalidatePath } from "next/cache";\n\nexport async function deleteItem(id: string): Promise<void> {\n  await removeItem(id);\n  revalidatePath("/items");\n}\n';
const client = (refresh: boolean) =>
  `"use client";\n${refresh ? 'import { useRouter } from "next/navigation";\n' : ""}import { deleteItem } from "./actions";\n\nexport function DeleteButton({ id }: { id: string }) {\n${refresh ? "  const router = useRouter();\n" : ""}  const onDelete = async () => {\n    await deleteItem(id);\n    toast("Deleted");\n${refresh ? "    router.refresh();\n" : ""}  };\n  return <button onClick={onDelete}>Delete</button>;\n}\n`;

export const NO_ROUTER_REFRESH_AFTER_REVALIDATING_ACTION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Do not call router.refresh() after awaiting a Server Action that always revalidates.",
  rationale:
    "When a Server Action calls revalidatePath, updateTag or one-argument revalidateTag, Next.js renders the current route into the action response and the client applies it. A following router.refresh() sends a second request and renders the same route again.",
  remediation: "Remove the router.refresh() call, and the router when nothing else uses it.",
  category: "performance",
  limitations: [
    "Does not read the revalidated path. Through Next.js 16, a revalidatePath call in a Server Action re-renders the route being viewed whatever path it names; the Next.js documentation calls that temporary. When Next.js narrows it to the named path, this rule must compare the path before it stays an error.",
    "Reads named value imports from relative modules with a module-level \"use server\" directive. Alias, package and re-exported imports are not followed.",
    "An action qualifies only when an unconditional top-level revalidatePath, updateTag or one-argument revalidateTag from next/cache runs before every return. Conditional, callback or try-wrapped revalidation does not qualify.",
    "Reports only a no-argument refresh() on a const useRouter() result from next/navigation when it runs in the same block after the awaited action with no other await between them. A preceding try statement counts when its catch always returns or throws.",
  ],
  examples: [
    { id: "action-revalidates", title: "Let the action response update the route", outcome: "no-match", files: [{ path: "src/actions.ts", source: ACTION }, { path: "src/delete-button.tsx", source: client(false) }], focusPath: "src/delete-button.tsx", expectedCount: 0, public: true },
    { id: "refresh-after-revalidation", title: "Do not refresh after a revalidating action", outcome: "match", files: [{ path: "src/actions.ts", source: ACTION }, { path: "src/delete-button.tsx", source: client(true) }], focusPath: "src/delete-button.tsx", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
