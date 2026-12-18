import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import { MemoryRouter, Route, Routes } from "react-router";
import { Toaster } from "sonner";
import { describe, expect, it } from "vitest";
import { makeStore } from "@/app/store";
import { startEvents } from "@/shared/api/events";
import type { RecorderStatus, SceneSummary } from "@/shared/api/generated";
import { FakeEventSource } from "@/test/events";
import { makeScene } from "@/test/scenes";
import { fakeServer, json } from "@/test/server";
import { makeStatus } from "@/test/status";
import { RecordingPanel } from "./RecordingPanel";

const LIVE = makeScene({
  id: "2026-12-01-garten",
  title: "Garten",
  description: "Im Herbst",
  live: true,
  frame_count: 2400,
  real_duration_s: 3 * 86400,
});

const NONE: Partial<RecorderStatus> = {
  state: "no_live_scene",
  live_scene_id: null,
  live_scene_title: null,
  interval_s: null,
};

/** How many toasts say that another phone ended the recording. */
const elsewhere = () =>
  screen.queryAllByText("Die Aufnahme wurde anderswo beendet.").length;

/**
 * The panel over this recorder and scene list, on the Recorder tab with a
 * route to a scene's page; returns what it sends besides reading, `emit`
 * for a new recorder status and `emitScenes` for a new scene list from
 * the event stream. With scenes null the list never comes in.
 */
function renderPanel(
  recorder: Partial<RecorderStatus> = {},
  scenes: SceneSummary[] | null = [LIVE],
  // A change is answered once this is through, with what it brings or OK.
  answered: Promise<Response | void> = Promise.resolve(),
) {
  const requests = fakeServer((request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/status") return json(makeStatus(recorder));
    if (path === "/api/scenes") {
      return scenes === null ? new Promise(() => {}) : json(scenes);
    }
    return answered.then((answer) => answer ?? json({ id: LIVE.id }));
  });
  const store = makeStore();
  const stream = new FakeEventSource();
  startEvents(store.dispatch, () => stream as unknown as EventSource);
  const emit = (next: Partial<RecorderStatus>) =>
    act(() => stream.emit("status", makeStatus(next)));
  const emitScenes = (next: SceneSummary[]) =>
    act(() => stream.emit("scenes", next));
  render(
    <Provider store={store}>
      <MemoryRouter initialEntries={["/recorder"]}>
        <Routes>
          <Route path="/recorder" element={<RecordingPanel />} />
          <Route path="/szenen/:id" element={<p>Szenenseite</p>} />
        </Routes>
      </MemoryRouter>
      <Toaster />
    </Provider>,
  );
  const path = (request: Request) => new URL(request.url).pathname;
  const sent = () => requests.filter((request) => request.method !== "GET");
  return { user: userEvent.setup(), sent, path, emit, emitScenes };
}

/** The toast with this text; toasts of earlier tests may still be up. */
async function findToast(text: string): Promise<HTMLElement> {
  const found = await screen.findByText(text);
  return found.closest("[data-sonner-toast]") as HTMLElement;
}

/** The toasts with this text that are up now. */
const toasts = (text: string) => screen.queryAllByText(text);

/** The toast with this text that is not among `before`. */
async function newToast(
  text: string,
  before: HTMLElement[],
): Promise<HTMLElement> {
  let found: HTMLElement | undefined;
  await waitFor(() => {
    found = toasts(text).find((element) => !before.includes(element));
    expect(found).toBeDefined();
  });
  return found!.closest("[data-sonner-toast]") as HTMLElement;
}

/** The panel's buttons by name, in order. */
function buttons(): string[] {
  const panel = screen.getByRole("region", { name: "Aufnahme" });
  return within(panel)
    .getAllByRole("button")
    .map((button) => button.getAttribute("aria-label") ?? button.textContent!);
}

const CHIPS = ["10 s", "30 s", "1 min", "5 min", "Eigenes"];
const TEMPOS = ["Standard", "1×", "2×", "3×", "4×", "6×", "8×", "10×"];

/** The open sheet, whose fields share their names with the page's. */
const sheet = () => within(screen.getByRole("dialog"));

/**
 * The open sheet holds the focus itself, not a field: on a phone a focused
 * field would bring up the keyboard before anyone tapped it.
 */
function expectSheetFocused() {
  const active = document.activeElement;
  expect(active).not.toBeInstanceOf(HTMLInputElement);
  expect(active).not.toBeInstanceOf(HTMLTextAreaElement);
  expect(active).toBe(screen.getByRole("dialog"));
}

describe("recording panel", () => {
  it("Läuft: scene, live since, frames, interval and last capture; pause, end and its settings", async () => {
    renderPanel();

    expect(await screen.findByText("Live · seit 3 Tagen")).not.toBeNull();
    expect(screen.getByRole("heading", { name: "Garten" })).not.toBeNull();
    expect(
      screen.getByText("2.400 Bilder · alle 30 s · letzte vor 12 s"),
    ).not.toBeNull();
    await screen.findByRole("button", { name: "Speichern" });
    expect(buttons()).toEqual([
      "Pausieren",
      "Beenden",
      ...TEMPOS,
      ...CHIPS,
      "Speichern",
      "Löschen",
    ]);
  });

  it("says why the live scene cannot be deleted, and sends nothing", async () => {
    const { user, sent } = renderPanel();

    const remove = await screen.findByRole("button", { name: "Löschen" });
    expect(remove.getAttribute("aria-disabled")).toBe("true");
    expect(remove.getAttribute("aria-describedby")).not.toBeNull();
    expect(
      document.getElementById(remove.getAttribute("aria-describedby")!)
        ?.textContent,
    ).toMatch(/Live-Szene lässt sich nicht löschen.*Beende zuerst/);
    await user.click(remove);
    expect(sent()).toEqual([]);
  });

  it("Pausiert: says so and resumes instead of pausing", async () => {
    renderPanel({ state: "paused", paused: true });

    expect(await screen.findByText("Pausiert")).not.toBeNull();
    expect(screen.queryByText(/^Live/)).toBeNull();
    expect(buttons().slice(0, 2)).toEqual(["Fortsetzen", "Beenden"]);
  });

  it("Keine Aufnahme: offers only a new recording", async () => {
    renderPanel(NONE, []);

    expect(
      await screen.findByRole("heading", { name: "Neue Aufnahme" }),
    ).not.toBeNull();
    expect(screen.getByText(/^Keine Aufnahme läuft/)).not.toBeNull();
    expect(buttons()).toEqual([...CHIPS, "Aufnahme starten"]);
  });

  it("shows the last error and a recorder that does not answer", async () => {
    renderPanel({
      reporting: false,
      last_error: "camera: timeout",
      last_error_at: "2026-12-03T14:05:00+01:00",
    });

    expect(await screen.findByText("camera: timeout")).not.toBeNull();
    expect(screen.getByText("Recorder antwortet nicht")).not.toBeNull();
  });

  it.each([
    [false, "Pausieren", "/api/recording/pause"],
    [true, "Fortsetzen", "/api/recording/resume"],
  ])("paused %s: %s calls %s", async (paused, name, endpoint) => {
    const { user, sent, path } = renderPanel({ paused });

    await user.click(await screen.findByRole("button", { name }));

    await waitFor(() => expect(sent()).toHaveLength(1));
    expect([sent()[0].method, path(sent()[0])]).toEqual(["POST", endpoint]);
  });

  it("keeps the focus on the button from Pausieren to Fortsetzen", async () => {
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    const { user, sent, emit } = renderPanel({}, [LIVE], answered);

    const button = await screen.findByRole("button", { name: "Pausieren" });
    await user.click(button);
    await waitFor(() => expect(sent()).toHaveLength(1));
    // Busy, but not disabled: a disabled button would lose the focus.
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(false);
    expect(document.activeElement).toBe(button);
    await user.click(button);
    expect(sent()).toHaveLength(1);
    await emit({ paused: true });
    answer();

    const resume = await screen.findByRole("button", { name: "Fortsetzen" });
    expect(document.activeElement).toBe(resume);
    await waitFor(() =>
      expect(resume.getAttribute("aria-disabled")).toBe("false"),
    );
  });

  it("waits for the scene list before its settings", async () => {
    renderPanel({}, null);

    expect(await screen.findByText("Lade Szene …")).not.toBeNull();
    expect(screen.queryByLabelText("Titel")).toBeNull();
  });
});

describe("the live scene's settings", () => {
  async function renderForm(recorder: Partial<RecorderStatus> = {}) {
    const page = renderPanel(recorder);
    await screen.findByLabelText("Titel");
    return page;
  }

  const chosen = () =>
    within(screen.getByRole("group", { name: "Intervall" })).getByRole(
      "button",
      { pressed: true },
    ).textContent;

  it("starts from the scene and the recorder's interval", async () => {
    await renderForm({ interval_s: 300 });

    expect(screen.getByLabelText<HTMLInputElement>("Titel").value).toBe(
      "Garten",
    );
    expect(
      screen.getByLabelText<HTMLTextAreaElement>("Beschreibung").value,
    ).toBe("Im Herbst");
    expect(chosen()).toBe("5 min");
    expect(
      screen
        .getByRole("switch", { name: /In der Wiedergabe zeigen/ })
        .getAttribute("aria-checked"),
    ).toBe("true");
  });

  it("retimes alone when only the interval was edited", async () => {
    const { user, sent, path } = await renderForm();

    await user.click(screen.getByRole("button", { name: "5 min" }));
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(sent()).toHaveLength(1));
    expect([sent()[0].method, path(sent()[0])]).toEqual([
      "PATCH",
      "/api/recording",
    ]);
    expect(await sent()[0].json()).toEqual({ interval_s: 300 });
    expect(
      await screen.findByText("Gespeichert. Intervall jetzt 5 min."),
    ).not.toBeNull();
  });

  it("sends the scene's fields and the interval, each to its place", async () => {
    const { user, sent, path } = await renderForm();

    const title = screen.getByLabelText("Titel");
    await user.clear(title);
    await user.type(title, "Garten im Herbst");
    await user.click(screen.getByRole("button", { name: "Eigenes" }));
    const amount = screen.getByLabelText("Eigenes Intervall");
    await user.clear(amount);
    await user.type(amount, "45");
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent().map((request) => path(request))).toEqual([
      `/api/scenes/${LIVE.id}`,
      "/api/recording",
    ]);
    expect(await sent()[0].json()).toEqual({ title: "Garten im Herbst" });
    expect(await sent()[1].json()).toEqual({ interval_s: 45 });
  });

  it("sends nothing when nothing was edited", async () => {
    const { user, sent } = await renderForm();

    await user.click(screen.getByRole("button", { name: "Speichern" }));

    expect(await screen.findByText("Nichts geändert.")).not.toBeNull();
    expect(sent()).toEqual([]);
  });

  it("follows an interval another phone set while not edited here", async () => {
    const { emit } = await renderForm();
    expect(chosen()).toBe("30 s");

    await emit({ interval_s: 300 });

    await waitFor(() => expect(chosen()).toBe("5 min"));
  });

  it("follows another phone's interval into Eigenes when no chip has it", async () => {
    const { emit } = await renderForm();

    await emit({ interval_s: 45 });

    await waitFor(() =>
      expect(
        screen.getByLabelText<HTMLInputElement>("Eigenes Intervall").value,
      ).toBe("45"),
    );
  });

  it("keeps an interval chosen here when another phone retimes", async () => {
    const { user, emit } = await renderForm();
    await user.click(screen.getByRole("button", { name: "1 min" }));

    await emit({ interval_s: 300 });

    expect(chosen()).toBe("1 min");
  });

  it("keeps the title typed here while the description follows another phone", async () => {
    const { user, emitScenes } = await renderForm();
    await user.type(screen.getByLabelText("Titel"), " am Teich");

    await emitScenes([{ ...LIVE, description: "Von B" }]);

    await waitFor(() =>
      expect(
        screen.getByLabelText<HTMLTextAreaElement>("Beschreibung").value,
      ).toBe("Von B"),
    );
    expect(screen.getByLabelText<HTMLInputElement>("Titel").value).toBe(
      "Garten am Teich",
    );
  });

  it("shows the server's error for the interval at that field", async () => {
    const msg = "Das Intervall muss zwischen 1 s und 1 Tag liegen.";
    const { user } = await renderForm();
    fakeServer((request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/status") return json(makeStatus());
      if (path === "/api/scenes") return json([LIVE]);
      return json(
        { detail: [{ type: "x", loc: ["body", "interval_s"], msg }] },
        422,
      );
    });

    await user.click(screen.getByRole("button", { name: "Eigenes" }));
    const amount = screen.getByLabelText("Eigenes Intervall");
    await user.clear(amount);
    await user.type(amount, "0");
    await user.click(screen.getByRole("button", { name: "Speichern" }));

    await waitFor(() =>
      expect(amount.getAttribute("aria-invalid")).toBe("true"),
    );
    const described = amount.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(described)?.textContent).toBe(msg);
  });
});

describe("ending a recording", () => {
  async function openSheet() {
    const page = renderPanel();
    await screen.findByText("Live · seit 3 Tagen");
    await page.user.click(screen.getByRole("button", { name: "Beenden" }));
    return page;
  }

  it("opens with the focus on the sheet, not in the title", async () => {
    await openSheet();

    expectSheetFocused();
  });

  it("asks first, with what was recorded and the fields filled in", async () => {
    const { sent } = await openSheet();

    const dialog = screen.getByRole("dialog", { name: "Aufnahme beenden" });
    expect(dialog.textContent).toContain("3 Tage · 2.400 Bilder");
    expect(sheet().getByLabelText<HTMLInputElement>("Titel").value).toBe(
      "Garten",
    );
    expect(sheet().getByLabelText<HTMLInputElement>("Beschreibung").value).toBe(
      "Im Herbst",
    );
    const toggle = sheet().getByRole("switch", {
      name: "In der Wiedergabe zeigen",
    });
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    expect(sent()).toEqual([]);
  });

  it("sends title, description and hidden in one request", async () => {
    const { user, sent, path } = await openSheet();

    const title = sheet().getByLabelText("Titel");
    await user.clear(title);
    await user.type(title, "Garten im Herbst");
    await user.clear(sheet().getByLabelText("Beschreibung"));
    await user.type(sheet().getByLabelText("Beschreibung"), "Laub");
    await user.click(sheet().getByText("In der Wiedergabe zeigen"));
    await user.click(
      screen.getByRole("button", { name: "Beenden und speichern" }),
    );

    await waitFor(() => expect(sent()).toHaveLength(1));
    expect([sent()[0].method, path(sent()[0])]).toEqual([
      "POST",
      "/api/recording/stop",
    ]);
    expect(await sent()[0].json()).toEqual({
      scene: LIVE.id,
      title: "Garten im Herbst",
      description: "Laub",
      hidden: true,
    });
    expect(
      await screen.findByText(
        "„Garten im Herbst“ ist gespeichert und ausgeblendet.",
      ),
    ).not.toBeNull();
  });

  it("L11: the toast names the new place and opens the scene", async () => {
    const { user, sent } = await openSheet();

    await user.click(
      screen.getByRole("button", { name: "Beenden und speichern" }),
    );

    const toast = await findToast("„Garten“ ist jetzt Szene 1.");
    // Untouched fields stay as stored.
    expect(await sent()[0].json()).toEqual({ scene: LIVE.id });
    await user.click(within(toast).getByRole("button", { name: "Öffnen" }));
    expect(await screen.findByText("Szenenseite")).not.toBeNull();
  });

  it("sends only the changed title while the list is not in", async () => {
    const { user, sent } = renderPanel({}, null);
    await user.click(await screen.findByRole("button", { name: "Beenden" }));

    const title = sheet().getByLabelText("Titel");
    expect((title as HTMLInputElement).value).toBe("Garten");
    await user.clear(title);
    await user.type(title, "Teich");
    await user.click(
      screen.getByRole("button", { name: "Beenden und speichern" }),
    );

    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(await sent()[0].json()).toEqual({ title: "Teich", scene: LIVE.id });
  });

  it.each([
    [12, "„Garten“ ist jetzt Szene 1.", ["Öffnen"]],
    // No frame since the recorder took the scene up: perhaps none at all.
    [null, "„Garten“ ist beendet.", []],
  ])(
    "while the list is not in, a capture %s s ago tells the toast",
    async (age, text, actions) => {
      const { user } = renderPanel({ last_capture_age_s: age }, null);
      await user.click(await screen.findByRole("button", { name: "Beenden" }));
      const before = toasts(text);

      await user.click(
        screen.getByRole("button", { name: "Beenden und speichern" }),
      );

      const toast = await newToast(text, before);
      expect(
        within(toast)
          .queryAllByRole("button")
          .map(({ textContent }) => textContent)
          .filter((label) => label !== ""),
      ).toEqual(actions);
    },
  );

  it("sends once and keeps the focus while busy and after a 409", async () => {
    let answer: (response: Response) => void = () => {};
    const answered = new Promise<Response>((resolve) => (answer = resolve));
    const { user, sent } = renderPanel({}, [LIVE], answered);
    await user.click(await screen.findByRole("button", { name: "Beenden" }));
    const submit = screen.getByRole("button", {
      name: "Beenden und speichern",
    });

    await user.click(submit);
    await waitFor(() => expect(sent()).toHaveLength(1));
    expect(submit.getAttribute("aria-disabled")).toBe("true");
    expect(submit.hasAttribute("disabled")).toBe(false);
    await user.click(submit);
    await user.keyboard("{Enter}");
    expect(sent()).toHaveLength(1);
    expect(document.activeElement).toBe(submit);
    answer(json({ detail: "Diese Szene nimmt nicht mehr auf." }, 409));

    expect(
      await screen.findByText("Diese Szene nimmt nicht mehr auf."),
    ).not.toBeNull();
    await waitFor(() =>
      expect(submit.getAttribute("aria-disabled")).toBe("false"),
    );
    expect(document.activeElement).toBe(submit);
    expect(screen.getByRole("dialog")).not.toBeNull();
  });

  it("a scene without frames: says so, with nothing to open", async () => {
    const { user } = renderPanel({}, [{ ...LIVE, frame_count: 0 }]);
    await user.click(await screen.findByRole("button", { name: "Beenden" }));

    await user.click(
      screen.getByRole("button", { name: "Beenden und speichern" }),
    );

    const toast = await findToast("„Garten“ ist ohne Bilder beendet.");
    expect(within(toast).queryByRole("button")).toBeNull();
  });

  it.each([
    ["before", false],
    ["after", true],
  ])(
    "focuses Aufnahme starten once the stop is through (answer %s the event)",
    async (_, eventFirst) => {
      let answer = () => {};
      const answered = new Promise<void>((resolve) => (answer = resolve));
      const { user, sent, emit } = renderPanel({}, [LIVE], answered);
      await user.click(await screen.findByRole("button", { name: "Beenden" }));
      const before = elsewhere();

      await user.click(
        screen.getByRole("button", { name: "Beenden und speichern" }),
      );
      await waitFor(() => expect(sent()).toHaveLength(1));
      if (eventFirst) {
        await emit(NONE);
        await screen.findByRole("heading", { name: "Neue Aufnahme" });
        answer();
      } else {
        const toastsBefore = toasts("„Garten“ ist jetzt Szene 1.");
        answer();
        await newToast("„Garten“ ist jetzt Szene 1.", toastsBefore);
        await emit(NONE);
      }

      await waitFor(() =>
        expect(document.activeElement).toBe(
          screen.getByRole("button", { name: "Aufnahme starten" }),
        ),
      );
      // This phone ended it.
      expect(elsewhere()).toBe(before);
    },
  );

  it("an answer before the event: a later scene does not take the focus", async () => {
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    const { user, sent, emit } = renderPanel({}, [LIVE], answered);
    await user.click(await screen.findByRole("button", { name: "Beenden" }));
    await user.click(
      screen.getByRole("button", { name: "Beenden und speichern" }),
    );
    await waitFor(() => expect(sent()).toHaveLength(1));
    const before = toasts("„Garten“ ist jetzt Szene 1.");

    // The answer comes while the panel still shows the scene; then another
    // phone starts and, much later, ends another one.
    answer();
    await newToast("„Garten“ ist jetzt Szene 1.", before);
    await emit({ live_scene_id: "teich", live_scene_title: "Teich" });
    await screen.findByRole("heading", { name: "Teich" });
    const focused = document.activeElement;
    await emit(NONE);
    await screen.findByRole("heading", { name: "Neue Aufnahme" });

    const start = screen.getByRole("button", { name: "Aufnahme starten" });
    expect(document.activeElement).not.toBe(start);
    expect(document.activeElement).toBe(focused);
  });

  it.each([
    ["ends", NONE],
    ["changes", { live_scene_id: "teich", live_scene_title: "Teich" }],
  ])(
    "the live scene %s elsewhere: the sheet closes and says so",
    async (_, next) => {
      const { emit, sent } = await openSheet();
      const before = elsewhere();

      await emit(next);

      await waitFor(() => expect(elsewhere()).toBe(before + 1));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(sent()).toEqual([]);
    },
  );

  it("sends nothing when cancelled", async () => {
    const { user, sent } = await openSheet();

    await user.click(screen.getByRole("button", { name: "Abbrechen" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent()).toEqual([]);
  });
});

describe("a new recording", () => {
  async function renderForm() {
    const page = renderPanel(NONE, []);
    await screen.findByRole("button", { name: "Aufnahme starten" });
    return page;
  }

  /** The start request's body, once it is sent. */
  async function started(sent: () => Request[]) {
    await waitFor(() => expect(sent()).toHaveLength(1));
    return sent()[0].json();
  }

  it("sends title, description and the chosen chip's interval", async () => {
    const { user, sent, path } = await renderForm();

    await user.type(screen.getByLabelText("Titel"), "Bühne");
    await user.type(screen.getByLabelText("Beschreibung"), "Aufbau");
    await user.click(screen.getByRole("button", { name: "5 min" }));
    await user.click(screen.getByRole("button", { name: "Aufnahme starten" }));

    expect(await started(sent)).toEqual({
      title: "Bühne",
      description: "Aufbau",
      interval_s: 300,
    });
    expect(path(sent()[0])).toBe("/api/recording");
  });

  it("offers 10 s, 30 s, 1 min, 5 min and Eigenes; 30 s at first", async () => {
    await renderForm();

    const chips = screen.getByRole("group", { name: "Intervall" });
    expect(
      within(chips)
        .getAllByRole("button")
        .map(({ textContent }) => textContent),
    ).toEqual(CHIPS);
    expect(
      within(chips).getByRole("button", { pressed: true }).textContent,
    ).toBe("30 s");
    expect(screen.queryByLabelText("Eigenes Intervall")).toBeNull();
  });

  it("Eigenes takes the typed interval", async () => {
    const { user, sent } = await renderForm();

    await user.type(screen.getByLabelText("Titel"), "Bühne");
    await user.click(screen.getByRole("button", { name: "Eigenes" }));
    const amount = screen.getByLabelText("Eigenes Intervall");
    await user.clear(amount);
    await user.type(amount, "2");
    await user.click(screen.getByRole("button", { name: "Minuten" }));
    await user.click(screen.getByRole("button", { name: "Aufnahme starten" }));

    expect((await started(sent)).interval_s).toBe(120);
  });

  it("sends once while the start is under way", async () => {
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    const { user, sent } = renderPanel(NONE, [], answered);
    const submit = await screen.findByRole("button", {
      name: "Aufnahme starten",
    });

    await user.type(screen.getByLabelText("Titel"), "Bühne");
    await user.click(submit);
    await waitFor(() => expect(sent()).toHaveLength(1));
    await user.click(submit);

    expect(sent()).toHaveLength(1);
    expect(submit.getAttribute("aria-disabled")).toBe("true");
    answer();
  });

  it("focuses Pausieren once the recording runs", async () => {
    const { user, sent, emit } = await renderForm();

    await user.type(screen.getByLabelText("Titel"), "Bühne");
    await user.click(screen.getByRole("button", { name: "Aufnahme starten" }));
    await waitFor(() => expect(sent()).toHaveLength(1));
    await emit({});

    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Pausieren" }),
      ),
    );
  });

  it("shows the server's error for the title at that field", async () => {
    const msg = "Der Titel muss 1 bis 80 Zeichen lang sein.";
    const { user } = await renderForm();
    // From here on the server refuses the start.
    fakeServer((request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/status") return json(makeStatus(NONE));
      if (path === "/api/scenes") return json([]);
      return json(
        { detail: [{ type: "x", loc: ["body", "title"], msg }] },
        422,
      );
    });
    await user.click(screen.getByRole("button", { name: "Aufnahme starten" }));

    const input = screen.getByLabelText("Titel");
    await waitFor(() =>
      expect(input.getAttribute("aria-invalid")).toBe("true"),
    );
    const described = input.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(described)?.textContent).toBe(msg);
  });
});
