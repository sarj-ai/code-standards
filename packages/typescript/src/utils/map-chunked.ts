/** @fileoverview map-chunked — run an async mapper over a list, a limited number of items at a time. */

export async function mapChunked<T, R>(
  items: readonly T[],
  mapper: (item: T, index: number) => Promise<R>,
  chunkSize = 32,
): Promise<R[]> {
  const results: R[] = [];
  for (let start = 0; start < items.length; start += chunkSize) {
    const chunk = items.slice(start, start + chunkSize);
    results.push(...(await Promise.all(chunk.map(async (item, offset) => mapper(item, start + offset)))));
  }
  return results;
}
