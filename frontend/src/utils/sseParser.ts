/**
 * Parse complete SSE `data: ...` payloads from an incremental stream buffer,
 * returning any trailing incomplete event fragment.
 */
export function consumeSseChunk(
  buffer: string,
  chunkText: string,
  onEvent: (event: Record<string, unknown>) => void
): string {
  const combined = buffer + chunkText;
  const blocks = combined.split(/\r?\n\r?\n/);
  const remainder = blocks.pop() ?? '';

  for (const block of blocks) {
    const dataLines = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart());
    if (dataLines.length === 0) continue;
    const rawJson = dataLines.join('\n').trim();
    if (!rawJson) continue;
    const parsed = JSON.parse(rawJson) as Record<string, unknown>;
    onEvent(parsed);
  }
  return remainder;
}
