export type View = "agent" | "claims" | "overview";

export async function readCookie() {
  const { cookies } = await import("next/headers");
  return cookies;
}
