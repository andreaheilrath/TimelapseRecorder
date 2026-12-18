import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import { fakeServer, json } from "@/test/server";
import { PlayerPage } from "./PlayerPage";

const OVERLAY = {
  title: "never",
  symbol: "on_press",
  progress_bar: "on_press",
  day: "on_press",
  hours: "on_press",
  minutes: "on_press",
};
const DEFAULTS = {
  preview_s: 3,
  overlay: OVERLAY,
  service_ring: true,
  rotation: 0,
  frame_rotation: 0,
};

/** save: how the server answers a PUT, given the body sent. */
function renderCard(save: (body: unknown) => Response = (body) => json(body)) {
  const requests = fakeServer(async (request) => {
    if (request.method === "GET") return json(DEFAULTS);
    if (request.method === "DELETE") return json(DEFAULTS);
    return save(await request.clone().json());
  });
  render(
    <Provider store={makeStore()}>
      <PlayerPage />
      <Toaster />
    </Provider>,
  );
  const sent = async () =>
    Promise.all(
      requests.filter((r) => r.method === "PUT").map((r) => r.clone().json()),
    );
  const user = userEvent.setup();
  // Once the settings are in.
  const open = async () => {
    await screen.findByRole("group", { name: "Szenentitel" });
  };
  return { user, requests, sent, open };
}

function group(name: string) {
  return screen.getByRole("group", { name });
}

describe("player page", () => {
  it("shows the stored choice of every element", async () => {
    const { open } = renderCard();
    await open();

    const title = await screen.findByRole("group", { name: "Szenentitel" });
    expect(within(title).getByRole("radio", { name: "Nie" })).toHaveProperty(
      "checked",
      true,
    );
    expect(
      within(group("Tag")).getByRole("radio", { name: "Bei Tastendruck" }),
    ).toHaveProperty("checked", true);
  });

  it("saves a choice at once and shows it in the preview", async () => {
    const { user, sent, open } = renderCard();
    await open();
    await screen.findByRole("group", { name: "Szenentitel" });
    expect(screen.queryAllByText("Kirschblüte im Hof")).toHaveLength(0);

    await user.click(
      within(group("Szenentitel")).getByRole("radio", { name: "Immer" }),
    );

    await waitFor(async () =>
      expect(await sent()).toEqual([
        { ...DEFAULTS, overlay: { ...OVERLAY, title: "always" } },
      ]),
    );
    // Both previews: without and after a press.
    expect(screen.getAllByText("Kirschblüte im Hof")).toHaveLength(2);
  });

  it("raises the hours along with the minutes and says so", async () => {
    const { user, sent, open } = renderCard();
    await open();
    await screen.findByRole("group", { name: "Minuten" });

    await user.click(
      within(group("Minuten")).getByRole("radio", { name: "Immer" }),
    );

    await waitFor(async () =>
      expect(await sent()).toEqual([
        {
          ...DEFAULTS,
          overlay: { ...OVERLAY, hours: "always", minutes: "always" },
        },
      ]),
    );
    expect(screen.getByText(/^Stunden mit angepasst/)).not.toBeNull();
    expect(
      within(group("Stunden")).getByRole("radio", { name: "Immer" }),
    ).toHaveProperty("checked", true);
  });

  it("puts the old choice back when saving fails", async () => {
    const { user, open } = renderCard(() =>
      json({ detail: "Speichern fehlgeschlagen: keine Schreibrechte." }, 500),
    );
    await open();
    await screen.findByRole("group", { name: "Tag" });

    await user.click(within(group("Tag")).getByRole("radio", { name: "Nie" }));

    expect(await screen.findByText(/Speichern fehlgeschlagen/)).not.toBeNull();
    await waitFor(() =>
      expect(
        within(group("Tag")).getByRole("radio", { name: "Bei Tastendruck" }),
      ).toHaveProperty("checked", true),
    );
  });

  it("sets the title card in half seconds, down to off", async () => {
    const { user, sent, open } = renderCard();
    await open();
    const shorter = await screen.findByRole("button", { name: "Kürzer" });
    expect(screen.getByText("3 s")).not.toBeNull();

    await user.click(shorter);
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({ ...DEFAULTS, preview_s: 2.5 }),
    );
    expect(screen.getByText("2,5 s")).not.toBeNull();

    for (let i = 0; i < 5; i++) await user.click(shorter);
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({ ...DEFAULTS, preview_s: 0 }),
    );
    expect(screen.getByText("Aus")).not.toBeNull();
    expect(screen.getByText(/startet sofort/)).not.toBeNull();
    expect(shorter).toHaveProperty("disabled", true);
  });

  it("holds the title card until a press one step past the longest", async () => {
    const { user, sent, open } = renderCard();
    await open();
    const longer = await screen.findByRole("button", { name: "Länger" });

    for (let i = 0; i < 14; i++) await user.click(longer);
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({ ...DEFAULTS, preview_s: 10 }),
    );
    await user.click(longer);

    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({ ...DEFAULTS, preview_s: null }),
    );
    expect(screen.getByText("Bis Start")).not.toBeNull();
    expect(screen.getByText(/bis jemand Play/)).not.toBeNull();
    expect(longer).toHaveProperty("disabled", true);

    await user.click(screen.getByRole("button", { name: "Kürzer" }));
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({ ...DEFAULTS, preview_s: 10 }),
    );
  });

  it("turns the service ring off and on", async () => {
    const { user, sent, open } = renderCard();
    await open();
    const ring = await screen.findByRole("switch", {
      name: /^Ring beim Öffnen des Service-Modus zeigen/,
    });
    expect(ring.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText(/damit Besucher den Weg nicht/)).not.toBeNull();

    await user.click(ring);
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({
        ...DEFAULTS,
        service_ring: false,
      }),
    );
    expect(ring.getAttribute("aria-checked")).toBe("false");

    await user.click(ring);
    await waitFor(async () =>
      expect((await sent()).at(-1)).toEqual({
        ...DEFAULTS,
        service_ring: true,
      }),
    );
    expect(ring.getAttribute("aria-checked")).toBe("true");
  });

  it("puts the service ring back when saving fails", async () => {
    const { user, open } = renderCard(() =>
      json({ detail: "Speichern fehlgeschlagen: keine Schreibrechte." }, 500),
    );
    await open();
    const ring = await screen.findByRole("switch", {
      name: /^Ring beim Öffnen des Service-Modus zeigen/,
    });

    await user.click(ring);

    // AllBy: sonner keeps the toast of an earlier test in its store.
    expect(
      await screen.findAllByText(/Speichern fehlgeschlagen/),
    ).not.toHaveLength(0);
    await waitFor(() => expect(ring.getAttribute("aria-checked")).toBe("true"));
  });

  it("goes back to the defaults", async () => {
    const { user, requests, open } = renderCard();
    await open();
    await user.click(
      await screen.findByRole("button", { name: "Auf Standard zurücksetzen" }),
    );

    await waitFor(() =>
      expect(requests.map((r) => r.method)).toContain("DELETE"),
    );
  });

  it("turns the screen at once, the stored turn chosen", async () => {
    const { user, sent, open } = renderCard();
    await open();
    const turn = await screen.findByRole("group", {
      name: "Bild auf dem Bildschirm drehen",
    });
    expect(
      within(turn).getByRole("radio", { name: "0°, nicht gedreht" }),
    ).toHaveProperty("checked", true);

    await user.click(
      within(turn).getByRole("radio", { name: "90° im Uhrzeigersinn" }),
    );

    await waitFor(async () =>
      expect(await sent()).toEqual([{ ...DEFAULTS, rotation: 90 }]),
    );
    expect(
      within(turn).getByRole("radio", { name: "90° im Uhrzeigersinn" }),
    ).toHaveProperty("checked", true);
  });
});
