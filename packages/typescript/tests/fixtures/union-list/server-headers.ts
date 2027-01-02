import { cookies } from "next/headers";

export type View = "agent" | "claims" | "overview";
export const read = () => cookies;
