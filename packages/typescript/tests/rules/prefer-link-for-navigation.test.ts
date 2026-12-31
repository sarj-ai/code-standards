import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-link-for-navigation.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const button = 'import { Button } from "@/components/ui/button";';
const next = (jsx: string, before = ""): string =>
  `import { usePathname, useRouter, useSearchParams } from "next/navigation"; ${button} export function View({ open, id }) { const router = useRouter(); const pathname = usePathname(); const params = useSearchParams(); ${before} return ${jsx}; }`;
const tanstack = (jsx: string, hook = "useNavigate()"): string =>
  `import { useNavigate } from "@tanstack/react-router"; ${button} export function View() { const navigate = ${hook}; return ${jsx}; }`;
const rendered = [{ messageId: "linkRenderedByButton" }];
const navigates = [{ messageId: "buttonOnlyNavigates" }];

ruleTester({ lang: "tsx" }).run("prefer-link-for-navigation", rule, {
  valid: [
    { name: "a link styled like a button", code: 'const view = <Link className={buttonVariants()} href="/orders">Orders</Link>;' },
    { name: "a Button that renders something else", code: `${button} const view = <Button render={<span />}>Orders</Button>;` },
    { name: "an icon named Link has no address", code: `${button} const view = <Button render={<Link />}>Orders</Button>;` },
    { name: "a Button from another kind of module", code: 'import { Button } from "@/components/radix"; const view = <Button render={<a href="/orders" />}>Orders</Button>;' },
    { name: "a menu item keeps its own role", code: 'import { DropdownMenuItem } from "@/components/ui/dropdown-menu"; const view = <DropdownMenuItem render={<a href="/orders" />}>Orders</DropdownMenuItem>;' },
    { name: "the handler does more", code: next("<Button onClick={() => { save(); router.push('/orders'); }}>Save</Button>") },
    { name: "the handler decides first", code: next("<Button onClick={() => { if (open) router.push('/orders'); }}>Back</Button>") },
    { name: "a link cannot be disabled", code: next("<Button disabled={open} onClick={() => router.push('/orders')}>Orders</Button>") },
    { name: "a toggle keeps its state", code: next("<Button aria-pressed={open} onClick={() => router.push('/orders')}>Orders</Button>") },
    { name: "a submit button has its own action", code: next("<button type='submit' onClick={() => router.push('/orders')}>Orders</button>") },
    { name: "spread props may replace the handler", code: next("<Button onClick={() => router.push('/orders')} {...open}>Orders</Button>") },
    { name: "a query change stays on the page", code: next("<Button onClick={() => router.push(`${pathname}?tab=all`)}>All</Button>") },
    { name: "a query-only address stays on the page", code: next("<Button onClick={() => router.push('?tab=all')}>All</Button>") },
    { name: "a joined query stays on the page", code: next("<Button onClick={() => router.push(pathname + '?' + params)}>All</Button>") },
    { name: "a joined query-only address stays on the page", code: next("<Button onClick={() => router.push('?' + params)}>All</Button>") },
    { name: "the bare pathname clears the query", code: next("<Button onClick={() => router.push(pathname)}>Clear</Button>") },
    { name: "a pathname with a fallback", code: next("<Button onClick={() => router.push(`${pathname ?? ''}?tab=all`)}>All</Button>") },
    { name: "a query address in a constant", code: next("<Button onClick={() => router.push(url)}>All</Button>", "const url = `${pathname}?tab=${id}`;") },
    { name: "either query stays on the page", code: next("<Button onClick={() => router.push(open ? '?tab=a' : '?tab=b')}>All</Button>") },
    { name: "a parent that closes adds its handler", code: next("<DialogClose render={<Button onClick={() => router.push('/orders')} />}>Orders</DialogClose>") },
    { name: "an asChild parent adds its handler", code: next("<DialogClose asChild><Button onClick={() => router.push('/orders')}>Orders</Button></DialogClose>") },
    { name: "another handler", code: next("<Button onClick={() => router.push('/orders')} onMouseDown={track}>Orders</Button>") },
    { name: "a loading button", code: next("<Button isLoading={open} onClick={() => router.push('/orders')}>Orders</Button>") },
    { name: "an explicit role on the Button", code: `${button} const view = <Button nativeButton={false} render={<a href="/orders" />} role="link">Orders</Button>;` },
    { name: "an explicit role on the link", code: `${button} const view = <Button nativeButton={false} render={<a href="/orders" role="link" />}>Orders</Button>;` },
    { name: "a parameter that shadows the import", code: `${button} const view = ({ Button }) => <Button render={<a href="/orders" />}>Orders</Button>;` },
    { name: "replace is not a link", code: next("<Button onClick={() => router.replace('/orders')}>Orders</Button>") },
    { name: "the address depends on the click", code: next("<Button onClick={(event) => router.push(hrefOf(event))}>Orders</Button>") },
    { name: "the address is known later", code: next("<Button onClick={async () => router.push(await create())}>Create</Button>") },
    { name: "another router", code: `${button} const view = (router) => <Button onClick={() => router.push("/orders")}>Orders</Button>;` },
    { name: "a table row is not a button", code: next("<tr onClick={() => router.push('/orders')}><td>Order</td></tr>") },
    { name: "TanStack search change", code: tanstack("<Button onClick={() => navigate({ search: {} })}>Clear</Button>") },
    { name: "TanStack navigation to the same route", code: tanstack("<Button onClick={() => navigate({ to: '/orders', search: {} })}>Clear</Button>", "useNavigate({ from: '/orders' })") },
    { name: "TanStack replace", code: tanstack("<Button onClick={() => navigate({ to: '/orders', replace: true })}>Orders</Button>") },
    { name: "tests are skipped", code: next("<Button onClick={() => router.push('/orders')}>Orders</Button>"), filename: "src/view.test.tsx" },
  ],
  invalid: [
    { name: "a framework link in render", code: `${button} const view = <Button render={<Link href="/orders" />}>Orders</Button>;`, errors: rendered },
    { name: "a plain anchor in render", code: `${button} const view = <Button nativeButton={false} render={<a href="/orders">Orders</a>} />;`, errors: rendered },
    { name: "a router link in render", code: `${button} const view = <Button render={<Link to="/orders" />}>Orders</Button>;`, errors: rendered },
    { name: "a link on one side of a condition", code: `${button} const view = (href) => <Button render={href ? <Link href={href} /> : undefined}>Orders</Button>;`, errors: rendered },
    { name: "the primitive itself", code: 'import { Button } from "@base-ui/react/button"; const view = <Button render={<a href="/orders" />}>Orders</Button>;', errors: rendered },
    { name: "an inline push", code: next("<Button onClick={() => router.push('/orders')}>Orders</Button>"), errors: navigates },
    { name: "a native button and a block", code: next("<button type='button' onClick={() => { router.push(`/orders/${id}`); }}>Order</button>"), errors: navigates },
    { name: "a named handler", code: next("<Button onClick={openOrders}>Orders</Button>", "const openOrders = () => { void router.push('/orders'); };"), errors: navigates },
    { name: "a function declaration", code: next("<Button onClick={openOrders}>Orders</Button>", "function openOrders() { router.push(ordersHref(id)); }"), errors: navigates },
    { name: "a button in another prop", code: next("<EmptyState action={<Button onClick={() => router.push('/orders')}>Orders</Button>} />"), errors: navigates },
    { name: "a joined path", code: next("<Button onClick={() => router.push('/orders/' + id)}>Order</Button>"), errors: navigates },
    { name: "a path in a constant", code: next("<Button onClick={() => router.push(href)}>Order</Button>", "const href = `/orders/${id}`;"), errors: navigates },
    { name: "either page", code: next("<Button onClick={() => router.push(open ? '/orders' : `/orders/${id}`)}>Order</Button>"), errors: navigates },
    { name: "event guards are not work", code: next("<Button onClick={(event) => { event.stopPropagation(); router.push('/orders'); }}>Orders</Button>"), errors: navigates },
    { name: "TanStack navigate", code: tanstack("<Button onClick={() => navigate({ search: { open: true }, to: '/orders' })}>Orders</Button>"), errors: navigates },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-link-for-navigation"])).resolves.toBeGreaterThan(0);
});
