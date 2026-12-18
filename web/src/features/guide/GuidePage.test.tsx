import { render, screen, within } from "@testing-library/react";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import type { ButtonPin, SystemInfo } from "@/shared/api/generated";
import { fakeServer, json } from "@/test/server";
import { GuidePage } from "./GuidePage";

const BUTTONS: ButtonPin[] = [
  {
    button: "back",
    symbol: "◀◀",
    name: "Zurück",
    gpio: 2,
    keycode: 30,
    in_config: true,
  },
  {
    button: "play",
    symbol: "▶/❚❚",
    name: "Play/Pause",
    gpio: 3,
    keycode: 31,
    in_config: true,
  },
  {
    button: "forward",
    symbol: "▶▶",
    name: "Vor",
    gpio: 4,
    keycode: 32,
    in_config: true,
  },
  {
    button: "prev",
    symbol: "|◀",
    name: "Vorherige",
    gpio: 17,
    keycode: 16,
    in_config: true,
  },
  {
    button: "next",
    symbol: "▶|",
    name: "Nächste",
    gpio: 27,
    keycode: 18,
    in_config: true,
  },
];

/** The buttons with NEXT on nextGpio; inConfig per button, or for all. */
function buttons(nextGpio = 27, inConfig: boolean | boolean[] = true) {
  return BUTTONS.map((b, i) => ({
    ...b,
    gpio: b.button === "next" ? nextGpio : b.gpio,
    in_config: Array.isArray(inConfig) ? inConfig[i] : inConfig,
  }));
}

function renderPage(
  buttonPins: ButtonPin[],
  configTxt: SystemInfo["config_txt"] = "read",
) {
  fakeServer(() =>
    json({
      version: "0.1.0 (abc1234)",
      host_name: "zeitmaschine",
      local_name: "zeitmaschine.local",
      addresses: [],
      buttons: buttonPins,
      config_txt: configTxt,
    }),
  );
  const { container } = render(
    <Provider store={makeStore()}>
      <MemoryRouter>
        <GuidePage />
      </MemoryRouter>
    </Provider>,
  );
  return container;
}

/** The table row of a button, by its German name. */
async function buttonRow(name: string) {
  const cell = await screen.findByText(name, { exact: false, selector: "td" });
  return within(cell.closest("tr")!)
    .getAllByRole("cell")
    .map((c) => c.textContent);
}

/** The screen reader's line for a physical pin. */
function pinLine(pin: number) {
  return screen
    .getAllByRole("listitem")
    .map((li) => li.textContent)
    .find((text) => text?.startsWith(`Pin ${pin}:`));
}

describe("guide page", () => {
  it("shows the pins the Pi uses, NEXT on GPIO 27", async () => {
    renderPage(buttons(27));

    expect((await buttonRow("Nächste")).slice(1)).toEqual(["27", "13"]);
    expect((await buttonRow("Zurück")).slice(1)).toEqual(["2", "3"]);
    expect(pinLine(13)).toBe("Pin 13: GPIO27, Taste ▶| Nächste");
    expect(pinLine(12)).toBe("Pin 12: GPIO18");
    expect(screen.queryByText(/Standardbelegung/)).toBeNull();
  });

  it("shows NEXT on GPIO 18 when config.txt says so", async () => {
    renderPage(buttons(18));

    expect((await buttonRow("Nächste")).slice(1)).toEqual(["18", "12"]);
    expect(pinLine(12)).toBe("Pin 12: GPIO18, Taste ▶| Nächste");
    expect(pinLine(13)).toBe("Pin 13: GPIO27");
  });

  it("shows where the battery clock goes", async () => {
    renderPage(buttons(18));

    const row = (wire: string) =>
      within(screen.getByText(wire, { selector: "td span" }).closest("tr")!)
        .getAllByRole("cell")
        .map((c) => c.textContent);
    await buttonRow("Nächste");
    expect(row("SDA")).toEqual(["SDA", "Schwarz", "GPIO23", "16"]);
    expect(row("VCC")).toEqual(["VCC", "Rot", "3V3", "17"]);
    expect([16, 17, 18, 20].map(pinLine)).toEqual([
      "Pin 16: GPIO23, Uhr SDA, Kabel Schwarz",
      "Pin 17: 3V3, Uhr VCC, Kabel Rot",
      "Pin 18: GPIO24, Uhr SCL, Kabel Braun",
      "Pin 20: GND, Uhr GND, Kabel Weiß",
    ]);
  });

  it("says when the pins are the defaults, not found on this device", async () => {
    renderPage(buttons(27, false));

    expect((await screen.findByRole("status")).textContent).toBe(
      "Standardbelegung, auf diesem Gerät nicht gefunden.",
    );
    expect(await buttonRow("Nächste")).not.toContain("(Standard)");
  });

  it("says when config.txt exists but cannot be read", async () => {
    renderPage(buttons(27, false), "unreadable");

    expect((await screen.findByRole("status")).textContent).toBe(
      "Standardbelegung, /boot/firmware/config.txt auf diesem Gerät nicht lesbar.",
    );
  });

  it("says that changes to config.txt need a restart", async () => {
    renderPage(buttons(18));

    expect(
      await screen.findByText(/gelten erst nach einem Neustart\.$/),
    ).toBeTruthy();
  });

  it("marks the buttons that fell back when only some were found", async () => {
    renderPage(buttons(18, [true, true, true, true, false]));

    expect((await screen.findByRole("status")).textContent).toMatch(
      /^Teilweise Standardbelegung: für ▶︎\| /,
    );
    expect((await buttonRow("Nächste"))[0]).toContain("(Standard)");
    expect((await buttonRow("Zurück"))[0]).not.toContain("(Standard)");
  });

  it("draws pin 1 top left and pin 2 top right", async () => {
    const container = renderPage(buttons());
    await screen.findByText("Nächste", { exact: false, selector: "td" });

    const drawings = container.querySelectorAll("svg[role=img]");
    expect(drawings).toHaveLength(1);
    for (const svg of drawings) {
      const at = (pin: number) => {
        const circle = svg.querySelector(`circle[data-pin="${pin}"]`)!;
        return [
          Number(circle.getAttribute("cx")),
          Number(circle.getAttribute("cy")),
        ];
      };
      const tops = [...svg.querySelectorAll("circle[data-pin]")].map((c) =>
        Number(c.getAttribute("cy")),
      );
      expect(at(1)[1]).toBe(Math.min(...tops));
      expect(at(2)[1]).toBe(at(1)[1]);
      expect(at(1)[0]).toBeLessThan(at(2)[0]);
    }
  });
});
