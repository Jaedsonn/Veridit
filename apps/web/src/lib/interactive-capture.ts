export const MAX_INTERACTIVE_MEDIA_BYTES = 16 * 1024 * 1024;
export const MAX_INTERACTIVE_SECONDS = 60;

export function captureSite(value: string): string | null {
  try {
    const url = new URL(value.trim());
    if ((url.protocol !== "https:" && url.protocol !== "http:") || url.username || url.password) return null;
    return url.href.length <= 2048 ? url.href : null;
  } catch {
    return null;
  }
}
