/** `$1,240.00` and `$0.001` share one rule: dollars, two decimals unless the value is smaller. */
export const money = (value: number) =>
  value === 0
    ? "$0.00"
    : Math.abs(value) < 0.01
      ? `$${value.toFixed(4)}`
      : `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** `1,284` — counts never carry decimals. */
export const num = (value: number) => value.toLocaleString("en-US");

/** `3fcca1…4623` — a digest is quoted by its ends in a table, in full in a sheet. */
export const shortDigest = (digest: string, head = 6, tail = 4) =>
  digest.length <= head + tail ? digest : `${digest.slice(0, head)}…${digest.slice(-tail)}`;

/** `550e8400-e29b-41d4-a716-446655440000` → `550e8400…0000`, for a column that has to hold one. */
export const shortUuid = (id: string) =>
  id.length <= 16 ? id : `${id.slice(0, 8)}…${id.slice(-4)}`;

/** `2026-09-29T15:04:11Z` → `2026-09-29 15:04 UTC`, as the record writes instants. */
export const instant = (iso: string) => {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(
    date.getUTCDate(),
  )} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
};
