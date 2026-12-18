import { describe, expect, it } from "vitest";
import { addressUrl } from "./address";

describe("address url", () => {
  it.each([
    ["192.168.1.20", "", "http://192.168.1.20/"],
    ["192.168.1.20", "8080", "http://192.168.1.20:8080/"],
    // An IPv6 address needs brackets, or its colons read as a port.
    ["fd00::20", "", "http://[fd00::20]/"],
    ["zeitmaschine.local", "", "http://zeitmaschine.local/"],
  ])("%s on port '%s' is opened as %s", (address, port, url) => {
    expect(addressUrl(address, port)).toBe(url);
  });
});
