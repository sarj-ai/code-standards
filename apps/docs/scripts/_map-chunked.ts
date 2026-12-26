export async function mapChunked<T, R>(
  items: readonly T[],
  mapper: (item: T, index: number) => Promise<R>,
  batchSize = 16,
): Promise<R[]> {
  const results: R[] = [];
  for (let start = 0; start < items.length; start += batchSize) {
    const batch = items.slice(start, start + batchSize);
    results.push(...(await Promise.all(batch.map((item, offset) => mapper(item, start + offset)))));
  }
  return results;
}
