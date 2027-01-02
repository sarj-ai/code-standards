export const BASE_URLS = [`https://a.example`, `https://b.example`, `https://c.example`] as const;
export type Endpoint = (typeof BASE_URLS)[number];
