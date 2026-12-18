import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { makeStore } from "@/app/store";
import { api } from "@/shared/api/generated";
import { fakeServer, json } from "@/test/server";
import { SystemPage } from "./SystemPage";

const INFO = {
  version: "0.1.0 (abc1234)",
  host_name: "zeitmaschine",
  local_name: "zeitmaschine.local",
  addresses: ["192.168.1.20", "fd00::20"],
  buttons: [],
  config_txt: "read",
  wlan: { mode: "client", ssid: "Atelier", automatic: null, join: null },
  throttled: null,
};

const NO_THROTTLE = {
  under_voltage: false,
  freq_capped: false,
  throttled: false,
  soft_temp_limit: false,
  under_voltage_occurred: false,
  freq_capped_occurred: false,
  throttled_occurred: false,
  soft_temp_limit_occurred: false,
};

const PLAYER = {
  preview_s: 3,
  overlay: {
    title: "never",
    symbol: "on_press",
    progress_bar: "on_press",
    day: "on_press",
    hours: "on_press",
    minutes: "on_press",
  },
  service_ring: true,
};

/** power: how the server answers a power action; info: GET /api/system. */
function renderPage(
  power: () => Response | Promise<Response> = () => json(null, 202),
  info: object = INFO,
) {
  const requests = fakeServer((request) => {
    if (request.method !== "GET") return power();
    const path = new URL(request.url).pathname;
    if (path === "/api/system/wlan/networks") return json({ networks: [] });
    return path === "/api/player" ? json(PLAYER) : json(info);
  });
  render(
    <Provider store={makeStore()}>
      <MemoryRouter>
        <SystemPage />
      </MemoryRouter>
    </Provider>,
  );
  const powerRequests = () =>
    requests
      .filter((r) => r.method === "POST")
      .map((r) => new URL(r.url).pathname);
  return { user: userEvent.setup(), requests, powerRequests };
}

const ACTIONS = [
  ["Herunterfahren", "Jetzt herunterfahren", "/api/system/shutdown"],
  ["Neu starten", "Jetzt neu starten", "/api/system/reboot"],
];

afterEach(() => {
  vi.useRealTimers();
});

describe("system page", () => {
  it("asks the system again every 10 s, so „jetzt“ stays current", async () => {
    vi.useFakeTimers();
    const { requests } = renderPage();
    const systemGets = () =>
      requests.filter((r) => new URL(r.url).pathname === "/api/system").length;
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(systemGets()).toBe(1);

    await act(() => vi.advanceTimersByTimeAsync(10_000));

    expect(systemGets()).toBe(2);
  });

  it("shows the version, host name, the .local link first, then the addresses", async () => {
    renderPage();

    expect(await screen.findByText("0.1.0 (abc1234)")).not.toBeNull();
    expect(screen.queryByText("zeitmaschine")).not.toBeNull();
    const links = screen
      .getAllByRole("link")
      .filter((a) => a.getAttribute("href")?.startsWith("http"))
      .map((a) => a.textContent);
    expect(links).toEqual([
      expect.stringMatching(/^http:\/\/zeitmaschine\.local[:/]/),
      expect.stringMatching(/^http:\/\/192\.168\.1\.20[:/]/),
      expect.stringMatching(/^http:\/\/\[fd00::20\][:/]/),
    ]);
  });

  it("shows the WLAN mode and network", async () => {
    renderPage();

    expect(await screen.findByText("Client „Atelier“")).not.toBeNull();
    expect(screen.queryByText(/Neustart/)).toBeNull();
  });

  it("says when the hotspot came up by itself, and why", async () => {
    renderPage(undefined, {
      ...INFO,
      wlan: {
        mode: "hotspot",
        ssid: "Zeitmaschine",
        automatic: "no_network",
        join: null,
      },
    });

    expect(
      await screen.findByText(
        "Hotspot (automatisch, kein bekanntes WLAN gefunden) „Zeitmaschine“",
      ),
    ).not.toBeNull();
    expect(
      screen.getByText("Nur bis zum nächsten Neustart, danach wieder Client."),
    ).not.toBeNull();
  });

  it("alerts to under-voltage now, with advice", async () => {
    renderPage(undefined, {
      ...INFO,
      throttled: { ...NO_THROTTLE, under_voltage: true },
    });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Strom: Unterspannung jetzt!");
    expect(alert.textContent).toContain(
      "das offizielle Netzteil und ein kurzes, dickes Kabel",
    );
  });

  it("notes an under-voltage since boot more softly", async () => {
    renderPage(undefined, {
      ...INFO,
      throttled: { ...NO_THROTTLE, under_voltage_occurred: true },
    });

    const note = await screen.findByRole("status");
    expect(note.textContent).toContain(
      "Die Stromversorgung war seit dem Start zeitweise zu schwach.",
    );
    expect(note.textContent).toContain("kurzes, dickes Kabel");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["off a Pi", null],
    ["with a good supply", NO_THROTTLE],
    ["when only throttled by heat", { ...NO_THROTTLE, throttled: true }],
    [
      "after heat since boot",
      { ...NO_THROTTLE, soft_temp_limit_occurred: true },
    ],
  ])("shows no power warning %s", async (_, throttled) => {
    renderPage(undefined, { ...INFO, throttled });

    await screen.findByText("0.1.0 (abc1234)");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("leads to WLAN wechseln and Player from rows, the guide is on Status", async () => {
    renderPage();

    const wlan = await screen.findByRole("link", { name: /^WLAN wechseln/ });
    const player = screen.getByRole("link", { name: /^Player/ });
    expect(wlan.getAttribute("href")).toBe("/system/wlan");
    expect(player.getAttribute("href")).toBe("/system/player");
    expect(screen.queryByRole("link", { name: "Anleitung" })).toBeNull();
  });

  it("E6: says on the Player row while the service ring is on", async () => {
    renderPage();

    const player = await screen.findByRole("link", { name: /^Player/ });
    await waitFor(() =>
      expect(player.textContent).toContain("Servicemodus-Ring an"),
    );
  });

  it("says nothing of the ring once it is off", async () => {
    fakeServer((request) =>
      new URL(request.url).pathname === "/api/player"
        ? json({ ...PLAYER, service_ring: false })
        : json(INFO),
    );
    const store = makeStore();
    render(
      <Provider store={store}>
        <MemoryRouter>
          <SystemPage />
        </MemoryRouter>
      </Provider>,
    );

    // The row has had the settings to go by.
    await waitFor(() =>
      expect(
        api.endpoints.getPlayer.select()(store.getState()).data,
      ).toBeDefined(),
    );
    expect(
      screen.getByRole("link", { name: /^Player/ }).textContent,
    ).not.toContain("Ring");
  });

  it("brings the news of the last WLAN switch onto its row", async () => {
    renderPage(undefined, {
      ...INFO,
      wlan: {
        ...INFO.wlan,
        join: { ssid: "Atelier", state: "failed", reason: "not_found" },
      },
    });

    const wlan = await screen.findByRole("link", { name: /^WLAN wechseln/ });
    await waitFor(() =>
      expect(wlan.textContent).toContain(
        "Der Wechsel ins WLAN „Atelier“ hat nicht geklappt.",
      ),
    );
  });

  it.each(ACTIONS)(
    "%s is sent once, and only after it is confirmed",
    async (label, confirm, path) => {
      const { user, powerRequests } = renderPage();

      await user.click(screen.getByRole("button", { name: label }));

      expect(screen.getByRole("alertdialog").textContent).toContain(
        "Aufnahme und Anzeige stoppen",
      );
      expect(powerRequests()).toEqual([]);

      await user.click(screen.getByRole("button", { name: confirm }));

      await waitFor(() => expect(powerRequests()).toEqual([path]));
      expect(await screen.findByRole("status")).not.toBeNull();
      expect(
        screen.getByRole("button", { name: label }).hasAttribute("disabled"),
      ).toBe(true);
    },
  );

  it("sends one power action while the first is unanswered", async () => {
    const { user, powerRequests } = renderPage(() => new Promise(() => {}));

    await user.click(screen.getByRole("button", { name: "Neu starten" }));
    await user.click(screen.getByRole("button", { name: "Jetzt neu starten" }));
    for (const [label] of ACTIONS) {
      await user.click(screen.getByRole("button", { name: label }));
    }

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(powerRequests()).toEqual(["/api/system/reboot"]);
  });

  it("allows the power actions again after one failed", async () => {
    const { user } = renderPage(() => json({ detail: "kaputt" }, 500));

    await user.click(screen.getByRole("button", { name: "Neu starten" }));
    await user.click(screen.getByRole("button", { name: "Jetzt neu starten" }));

    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Herunterfahren" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
  });

  it("marks every request as coming from the app's own page", async () => {
    const { user, requests } = renderPage();
    await screen.findByText("0.1.0 (abc1234)");

    await user.click(screen.getByRole("button", { name: "Neu starten" }));
    await user.click(screen.getByRole("button", { name: "Jetzt neu starten" }));

    await waitFor(() =>
      expect(requests.map((r) => r.method)).toContain("POST"),
    );
    expect(requests.length).toBeGreaterThan(2);
    expect(requests.every((r) => r.headers.get("X-Zeitmaschine") === "1")).toBe(
      true,
    );
  });

  it.each(ACTIONS)("%s sends nothing when cancelled", async (label) => {
    const { user, powerRequests } = renderPage();

    await user.click(screen.getByRole("button", { name: label }));
    await user.click(screen.getByRole("button", { name: "Abbrechen" }));

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(powerRequests()).toEqual([]);
  });
});
