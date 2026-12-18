/**
 * The address to type into a phone; port as `location.port` gives it,
 * empty for the default.
 */
export function addressUrl(address: string, port: string): string {
  const host = address.includes(":") ? `[${address}]` : address;
  return `http://${host}${port && `:${port}`}/`;
}
