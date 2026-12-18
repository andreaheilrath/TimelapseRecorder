import type { ButtonPin } from "@/shared/api/generated";

/*
 * The Raspberry Pi 4B as the guide page draws it behind the pin diagram. Positions come from the
 * official mechanical drawing (RP-008343) in its own orientation: board
 * landscape, GPIO header along the top edge, USB and LAN on the right,
 * millimetres from the bottom-left corner with y pointing up. The page
 * shows the board turned 90° clockwise, as it lies in front of someone
 * holding a phone upright: header on the right, USB and LAN at the bottom.
 */

/** A point or box in the drawing's frame: mm, y up from the bottom edge. */
type DrawingBox = { x: number; y: number; width: number; height: number };

/** The same in the page's frame: mm, y down from the top-left corner. */
export type Box = { x: number; y: number; width: number; height: number };

export const BOARD = { width: 85, height: 56, radius: 3 };

/** Turned 90° clockwise: the drawing's bottom edge becomes the left edge. */
export function turn(box: DrawingBox): Box {
  return { x: box.y, y: box.x, width: box.height, height: box.width };
}

/** The board in the page's frame. */
export const PORTRAIT = { width: BOARD.height, height: BOARD.width };

/** A box by its centre, in the drawing's frame. */
function centred(
  cx: number,
  cy: number,
  width: number,
  height: number,
): DrawingBox {
  return { x: cx - width / 2, y: cy - height / 2, width, height };
}

export const MOUNTING_HOLES = [
  [3.5, 3.5],
  [61.5, 3.5],
  [3.5, 52.5],
  [61.5, 52.5],
].map(([x, y]) => turn(centred(x, y, 0, 0)));

// 2 × 20 pins at 2.54 mm, centred at x = 32.5, 3.5 mm in from the top edge.
export const PITCH = 2.54;
const HEADER_CENTRE = { x: 32.5, y: 52.5 };
const FIRST_PIN_X = HEADER_CENTRE.x - (19 * PITCH) / 2;

export const HEADER = turn(
  centred(HEADER_CENTRE.x, HEADER_CENTRE.y, 20 * PITCH, 2 * PITCH),
);

/** A connector on the board's edge; the label names it, it is not drawn. */
export type Part = { box: Box; label?: string; kind: "port" | "connector" };

// Port depths and the overhang past the edge are approximate; centres and
// widths are those of the drawing.
export const PARTS: Part[] = [
  // Right short edge: LAN and the two USB pairs, overhanging by about 2.
  { box: turn(centred(76, 45.75, 22, 16)), label: "LAN", kind: "port" },
  { box: turn(centred(78, 27, 18, 13.5)), label: "USB 3", kind: "port" },
  { box: turn(centred(78, 9, 18, 13.5)), label: "USB 2", kind: "port" },
  // Bottom long edge.
  { box: turn(centred(11.2, 2.5, 9, 7)), label: "Strom USB-C", kind: "port" },
  { box: turn(centred(26, 2.5, 7, 7)), label: "HDMI 0", kind: "port" },
  { box: turn(centred(39.5, 2.5, 7, 7)), label: "HDMI 1", kind: "port" },
  { box: turn(centred(53.5, 5, 7, 13)), label: "Audio", kind: "port" },
  // Camera (CSI) between HDMI 1 and the jack; display (DSI) at the left.
  { box: turn(centred(46.5, 12, 3, 20)), kind: "connector" },
  { box: turn(centred(4.5, 28, 3, 20)), kind: "connector" },
];

export const CHIPS = [
  turn(centred(29, 30, 15, 15)), // SoC
  turn(centred(45, 30, 10, 15)), // RAM
];

/** The header J8 as gpiozero's `pinout` lists it, pin 1 first. */
export const HEADER_NAMES = [
  ["3V3", "5V"],
  ["GPIO2", "5V"],
  ["GPIO3", "GND"],
  ["GPIO4", "GPIO14"],
  ["GND", "GPIO15"],
  ["GPIO17", "GPIO18"],
  ["GPIO27", "GND"],
  ["GPIO22", "GPIO23"],
  ["3V3", "GPIO24"],
  ["GPIO10", "GND"],
  ["GPIO9", "GPIO25"],
  ["GPIO11", "GPIO8"],
  ["GND", "GPIO7"],
  ["GPIO0", "GPIO1"],
  ["GPIO5", "GND"],
  ["GPIO6", "GPIO12"],
  ["GPIO13", "GND"],
  ["GPIO19", "GPIO16"],
  ["GPIO26", "GPIO20"],
  ["GND", "GPIO21"],
].flat();

/**
 * The battery clock (DS3231): its pins and where they go. SDA and SCL are
 * those of the i2c-rtc-gpio line in deploy/config-txt.block; the other two
 * are the nearest 3.3 V and GND. The labels have the colours of the cables
 * in the machine.
 */
export const CLOCK_WIRES: ClockWire[] = [
  {
    pin: 17,
    wire: "VCC",
    colour: "Rot",
    chip: "fill-red-600 bg-red-600",
    text: "fill-white text-white",
  },
  {
    pin: 16,
    wire: "SDA",
    colour: "Schwarz",
    chip: "fill-black bg-black",
    text: "fill-white text-white",
  },
  {
    pin: 18,
    wire: "SCL",
    colour: "Braun",
    chip: "fill-amber-900 bg-amber-900",
    text: "fill-white text-white",
  },
  {
    pin: 20,
    wire: "GND",
    colour: "Weiß",
    chip: "fill-white bg-white",
    text: "fill-black text-black",
  },
];

/** A cable of the battery clock; chip and text colour its label, as SVG
 * (fill) and as HTML (bg, text). */
export type ClockWire = {
  /** The physical pin on the Pi. */
  pin: number;
  /** The clock's pin. */
  wire: string;
  colour: string;
  chip: string;
  text: string;
};

export type PinKind = "button" | "clock" | "gnd" | "3v3" | "5v" | "other";

export type HeaderPin = {
  /** Physical pin number, 1–40. */
  pin: number;
  name: string;
  kind: PinKind;
  /** The button wired to it, if any. */
  button?: ButtonPin;
  /** The battery clock's cable on it, if any. */
  clock?: ClockWire;
  /** In the large diagram: row 0–19 from the top, column 0 left, 1 right. */
  row: number;
  column: 0 | 1;
  /** The pin's centre on the turned board, in mm. */
  x: number;
  y: number;
};

/**
 * The 40 pins with their place on the turned board and in the diagram.
 * Pin 1 is the end away from USB and LAN, in the inner row; even pins
 * are in the row at the board's edge (gpiozero, Pi 4B rev 1.1).
 */
export function headerPins(buttons: readonly ButtonPin[]): HeaderPin[] {
  return HEADER_NAMES.map((name, index) => {
    const pin = index + 1;
    const odd = pin % 2 === 1;
    const centre = turn(
      centred(
        FIRST_PIN_X + Math.floor(index / 2) * PITCH,
        HEADER_CENTRE.y + (odd ? -PITCH / 2 : PITCH / 2),
        0,
        0,
      ),
    );
    const button = buttons.find((b) => name === `GPIO${b.gpio}`);
    const clock = button ? undefined : CLOCK_WIRES.find((w) => w.pin === pin);
    const kind = kindOf(name);
    // Both the board and the diagram are turned the same way, so the
    // diagram's rows and columns follow from the board positions.
    const row = Math.floor((centre.y - HEADER.y) / PITCH);
    const column = Math.floor((centre.x - HEADER.x) / PITCH) as 0 | 1;
    return {
      pin,
      name,
      // Power and ground keep their colour, whatever is wired to them.
      kind: button ? "button" : clock && kind === "other" ? "clock" : kind,
      button,
      clock,
      row,
      column,
      x: centre.x,
      y: centre.y,
    };
  });
}

function kindOf(name: string): PinKind {
  if (name === "GND") return "gnd";
  if (name === "3V3") return "3v3";
  if (name === "5V") return "5v";
  return "other";
}

/** The physical pin of a GPIO, if the header has it. */
export function pinOf(gpio: number): number | undefined {
  const index = HEADER_NAMES.indexOf(`GPIO${gpio}`);
  return index < 0 ? undefined : index + 1;
}

/** Colours per kind, shared by the board, the diagram and its legend. */
export const KIND_STYLE: Record<
  PinKind,
  { pin: string; number: string; label: string; dot: string; legend: string }
> = {
  button: {
    pin: "fill-primary",
    number: "fill-primary-foreground",
    label: "fill-primary",
    dot: "bg-primary",
    legend: "Taste",
  },
  clock: {
    pin: "fill-violet-400",
    number: "fill-background",
    label: "fill-violet-400",
    dot: "bg-violet-400",
    legend: "Uhr",
  },
  gnd: {
    pin: "fill-foreground",
    number: "fill-background",
    label: "fill-foreground",
    dot: "bg-foreground",
    legend: "GND (Masse)",
  },
  "3v3": {
    pin: "fill-sky-400",
    number: "fill-background",
    label: "fill-sky-400",
    dot: "bg-sky-400",
    legend: "3,3 V",
  },
  "5v": {
    pin: "fill-destructive",
    number: "fill-background",
    label: "fill-destructive",
    dot: "bg-destructive",
    legend: "5 V",
  },
  other: {
    pin: "fill-muted",
    number: "fill-muted-foreground",
    label: "fill-muted-foreground/70",
    dot: "bg-muted",
    legend: "nicht belegt",
  },
};

/** The display's symbols in text style: iOS may draw ◀ and ▶ as emoji. */
export function textSymbol(symbol: string): string {
  return symbol.replace(/[◀▶]/g, "$&︎");
}
