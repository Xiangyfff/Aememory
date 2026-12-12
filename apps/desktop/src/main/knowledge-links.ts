export function isAllowedKnowledgeSource(value: unknown): value is string {
  if (typeof value !== "string" || value.length === 0 || value.length > 2048) return false;
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  if (url.protocol !== "https:" || url.username || url.password || url.port !== "") return false;
  const allowed = (process.env.COMPANION_SOURCE_HOSTS ?? "").split(",").map(host => host.trim());
  return allowed.includes(url.hostname);
}
