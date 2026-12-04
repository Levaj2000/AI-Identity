/** Join class names, dropping falsy values. The console passes conditional classes constantly. */
export function cn(...values: Array<string | false | null | undefined>) {
  return values.filter(Boolean).join(" ");
}
