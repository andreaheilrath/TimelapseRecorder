import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import type { SystemInfo, WlanJoin } from "@/shared/api/generated";
import { fakeServer, json } from "@/test/server";
import { WlanCard } from "./WlanPage";

const INFO: SystemInfo = {
  version: "0.1.0 (abc1234)",
  host_name: "zeitmaschine",
  local_name: "zeitmaschine.local",
  addresses: ["10.42.0.1"],
  buttons: [],
  config_txt: "read",
  wlan: { mode: "hotspot", ssid: "Zeitmaschine", automatic: null, join: null },
  throttled: null,
};

/** join: the last join; answer: how the server takes a join. */
async function renderCard({
  join = null,
  networks = [],
  answer = () => json(null, 202),
}: {
  join?: WlanJoin | null;
  networks?: object[];
  answer?: () => Response;
} = {}) {
  const requests = fakeServer((request) =>
    request.method === "POST" ? answer() : json({ networks }),
  );
  render(
    <Provider store={makeStore()}>
      <WlanCard info={{ ...INFO, wlan: { ...INFO.wlan, join } }} />
    </Provider>,
  );
  const joins = async () =>
    Promise.all(
      requests
        .filter((r) => r.method === "POST")
        .map(async (r) => [new URL(r.url).pathname, await r.clone().json()]),
    );
  return { user: userEvent.setup(), joins };
}

describe("WLAN card", () => {
  it("says what happens next before it switches, then sends name and password", async () => {
    const { user, joins } = await renderCard();

    await user.type(screen.getByLabelText("Name (SSID)"), "Atelier");
    await user.type(screen.getByLabelText("Passwort"), "geheim 42");
    await user.click(screen.getByRole("button", { name: "Verbinden" }));

    const dialog = await screen.findByRole("alertdialog");
    expect(dialog.textContent).toContain("Ins WLAN „Atelier“ wechseln?");
    expect(dialog.textContent).toContain("http://zeitmaschine.local");
    expect(dialog.textContent).toContain("Hotspot „Zeitmaschine“");
    expect(await joins()).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Jetzt wechseln" }));

    await waitFor(async () =>
      expect(await joins()).toEqual([
        ["/api/system/wlan/join", { ssid: "Atelier", password: "geheim 42" }],
      ]),
    );
    const status = await screen.findByText(
      "Wechsel ins WLAN „Atelier“ gestartet.",
    );
    expect(status).not.toBeNull();
    expect(screen.queryByLabelText("Passwort")).toBeNull();
  });

  it("refuses a short password at its field and sends nothing", async () => {
    const { user, joins } = await renderCard();

    await user.type(screen.getByLabelText("Name (SSID)"), "Atelier");
    await user.type(screen.getByLabelText("Passwort"), "kurz");
    await user.click(screen.getByRole("button", { name: "Verbinden" }));

    expect(
      screen.getByText(/Das Passwort muss 8 bis 63 Zeichen/),
    ).not.toBeNull();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(await joins()).toEqual([]);
  });

  it("takes an empty password for an open network", async () => {
    const { user } = await renderCard();

    await user.type(screen.getByLabelText("Name (SSID)"), "Bahnhof");
    await user.click(screen.getByRole("button", { name: "Verbinden" }));

    expect(await screen.findByRole("alertdialog")).not.toBeNull();
  });

  it("offers the networks of the last scan as a pick", async () => {
    const { user } = await renderCard({
      networks: [{ ssid: "Atelier", signal: 70, secure: true }],
    });

    await user.click(await screen.findByRole("button", { name: "Atelier" }));

    expect(
      (screen.getByLabelText("Name (SSID)") as HTMLInputElement).value,
    ).toBe("Atelier");
  });

  it("shows the password on request", async () => {
    const { user } = await renderCard();
    const field = screen.getByLabelText("Passwort") as HTMLInputElement;
    expect(field.type).toBe("password");

    await user.click(screen.getByRole("button", { name: "Passwort zeigen" }));

    expect(field.type).toBe("text");
  });

  it("says why the last join failed", async () => {
    await renderCard({
      join: { ssid: "Atelier", state: "failed", reason: "not_found" },
    });

    expect((await screen.findByRole("status")).textContent).toBe(
      "Der Wechsel ins WLAN „Atelier“ hat nicht geklappt. Das WLAN war nicht zu finden. Der Hotspot ist wieder an.",
    );
  });

  it("lets the form be sent again when the server refuses", async () => {
    const { user } = await renderCard({
      answer: () =>
        json({ detail: "Der Wechsel in ein WLAN läuft schon." }, 409),
    });

    await user.type(screen.getByLabelText("Name (SSID)"), "Atelier");
    await user.click(screen.getByRole("button", { name: "Verbinden" }));
    await user.click(
      await screen.findByRole("button", { name: "Jetzt wechseln" }),
    );

    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Verbinden" }) as HTMLButtonElement)
          .disabled,
      ).toBe(false),
    );
    expect(screen.queryByText(/gestartet/)).toBeNull();
  });
});
