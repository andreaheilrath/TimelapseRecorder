import { describe, expect, it } from "vitest";
import { joinNotice, passwordProblem, ssidProblem } from "./join";

describe("join checks", () => {
  it.each<[string, boolean]>([
    ["Atelier", true],
    ["x".repeat(32), true],
    // 16 umlauts are 32 bytes in UTF-8, 17 are 34.
    ["Ä".repeat(16), true],
    ["Ä".repeat(17), false],
    ["", false],
    ["Atel\nier", false],
  ])("the name %j is fine: %s", (ssid, fine) => {
    expect(ssidProblem(ssid) === null).toBe(fine);
  });

  it.each<[string, boolean]>([
    ["", true],
    ["12345678", true],
    [" ~!\\;#=x ", true],
    ["p".repeat(63), true],
    ["1234567", false],
    ["p".repeat(64), false],
    ["geheimär", false],
  ])("the password %j is fine: %s", (password, fine) => {
    expect(passwordProblem(password) === null).toBe(fine);
  });
});

describe("join notice", () => {
  it("says why a join failed and that the hotspot is back", () => {
    expect(
      joinNotice({
        ssid: "Atelier",
        state: "failed",
        reason: "wrong_password",
      }),
    ).toEqual({
      tone: "bad",
      text: "Der Wechsel ins WLAN „Atelier“ hat nicht geklappt. Das Passwort stimmt wohl nicht. Der Hotspot ist wieder an.",
    });
  });

  it("says when it joined", () => {
    expect(
      joinNotice({ ssid: "Atelier", state: "connected", reason: null }),
    ).toEqual({ tone: "ok", text: "Im WLAN „Atelier“ verbunden." });
  });
});
