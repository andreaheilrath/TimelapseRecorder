import { type ComponentProps, useId } from "react";
import {
  BOARD,
  type Box,
  CHIPS,
  type ClockWire,
  HEADER,
  type HeaderPin,
  KIND_STYLE,
  MOUNTING_HOLES,
  PARTS,
  PITCH,
  PORTRAIT,
  textSymbol,
} from "./board";

// In SVG units; the drawing scales to the card's width, about 1 px per unit
// on a 360 px phone.
const WIDTH = 300;
const ROW = 22;
const RADIUS = 9.5;
/** Pin 1's column; pin 2's is one row's width to the right. */
const PIN1_X = 139;
/** Room above the board's top edge. */
const TOP = 20;
// Labels end before the left column and start after the board's right edge.
const LABEL_GAP = 27;
/** The coloured label of a battery clock's cable, past the longest name. */
const CHIP = { width: 50, height: 16, offset: 46 };

/*
 * The board lies behind the pins at the diagram's scale, one row per pin
 * pitch, so every circle sits on its pin. At that scale the board is wider
 * than the card: what shows is the header's edge of it, the top with its
 * mounting hole and the LAN socket below. The board fades out to the left
 * and below the header.
 */
const SCALE = ROW / PITCH;
const PIN1 = { x: HEADER.x + PITCH / 2, y: HEADER.y + PITCH / 2 };
const OFFSET = { x: PIN1_X - PIN1.x * SCALE, y: TOP };
/** Where the board fades out below, in mm from its top edge. */
const FADE = { from: 64, to: 77 };
const HEIGHT = TOP + FADE.to * SCALE;

/** A point on the board, in mm, in the diagram's units. */
function onDiagram(x: number, y: number) {
  return { x: OFFSET.x + x * SCALE, y: OFFSET.y + y * SCALE };
}

/**
 * The 2 × 20 header, large, on the Pi 4B as it lies in front of the
 * reader: header on the right, LAN pointing down. Pin numbers in the
 * circles, the BCM name next to each pin, buttons with their symbol and
 * name and the battery clock's wires on the outside. Pin 1 top left, pin 2 top right.
 */
export function PinDiagram({ pins }: { pins: HeaderPin[] }) {
  return (
    <>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label="Stiftleiste mit 40 Pins auf dem Raspberry Pi 4B: Stiftleiste am rechten Rand, LAN-Buchse unten, Pin 1 oben links, Pin 2 oben rechts. Die Belegung folgt als Liste."
        className="block w-full"
      >
        <Board />
        <HeaderFrame />
        {pins.map((p) => (
          <PinRow key={p.pin} pin={p} />
        ))}
      </svg>
      <ol className="sr-only">
        {pins.map((p) => (
          <li key={p.pin}>{pinText(p)}</li>
        ))}
      </ol>
    </>
  );
}

function Board() {
  // Without colons, which url(#…) would not take.
  const id = useId().replace(/[^\w-]/g, "");
  const down = `${id}-down`;
  const left = `${id}-left`;
  const fadeFrom = onDiagram(0, FADE.from).y;
  return (
    <>
      <defs>
        <linearGradient
          id={`${down}-g`}
          gradientUnits="userSpaceOnUse"
          x1={0}
          x2={0}
          y1={fadeFrom}
          y2={HEIGHT}
        >
          <stop offset={0} stopColor="white" />
          <stop offset={1} stopColor="white" stopOpacity={0} />
        </linearGradient>
        <linearGradient
          id={`${left}-g`}
          gradientUnits="userSpaceOnUse"
          x1={0}
          x2={WIDTH / 4}
          y1={0}
          y2={0}
        >
          <stop offset={0} stopColor="white" stopOpacity={0} />
          <stop offset={1} stopColor="white" />
        </linearGradient>
        <mask id={down}>
          <rect width={WIDTH} height={HEIGHT} fill={`url(#${down}-g)`} />
        </mask>
        <mask id={left}>
          <rect width={WIDTH} height={HEIGHT} fill={`url(#${left}-g)`} />
        </mask>
      </defs>
      <g mask={`url(#${left})`} aria-hidden>
        <g
          mask={`url(#${down})`}
          transform={`translate(${OFFSET.x} ${OFFSET.y}) scale(${SCALE})`}
        >
          <rect
            width={PORTRAIT.width}
            height={PORTRAIT.height}
            rx={BOARD.radius}
            className="fill-ok/10 stroke-ok/60"
            {...LINE}
          />
          {MOUNTING_HOLES.map(({ x, y }) => (
            <circle
              key={`${x},${y}`}
              cx={x}
              cy={y}
              r={1.4}
              className="fill-card stroke-foreground/30"
              {...LINE}
            />
          ))}
          {CHIPS.map((box) => (
            <BoxShape
              key={`${box.x},${box.y}`}
              box={box}
              rx={0.8}
              className="fill-muted/70 stroke-foreground/15"
            />
          ))}
          {PARTS.map(({ box, label, kind }) => (
            <g key={`${box.x},${box.y}`}>
              <BoxShape
                box={box}
                rx={kind === "port" ? 0.6 : 0}
                className={
                  kind === "port"
                    ? "fill-secondary stroke-foreground/35"
                    : "fill-muted/70 stroke-foreground/15"
                }
              />
              {label === "LAN" && <LanOpening box={box} />}
            </g>
          ))}
        </g>
      </g>
    </>
  );
}

/** The RJ45 opening with its latch notch, facing the reader. */
function LanOpening({ box }: { box: Box }) {
  const opening = {
    x: box.x + 2.5,
    y: box.y + 6,
    width: box.width - 5,
    height: box.height - 7,
  };
  return (
    <>
      <BoxShape
        box={opening}
        className="fill-background/70 stroke-foreground/20"
      />
      <BoxShape
        box={{
          x: opening.x + opening.width / 2 - 2.2,
          y: opening.y + opening.height,
          width: 4.4,
          height: 2.4,
        }}
        className="fill-background/70"
        stroke="none"
      />
    </>
  );
}

/** Lines one unit wide whatever the board's scale. */
const LINE = { strokeWidth: 1, vectorEffect: "non-scaling-stroke" } as const;

function BoxShape({
  box,
  ...props
}: { box: Box } & Omit<ComponentProps<"rect">, "x" | "y">) {
  return (
    <rect
      x={box.x}
      y={box.y}
      width={box.width}
      height={box.height}
      {...LINE}
      {...props}
    />
  );
}

function HeaderFrame() {
  const corner = onDiagram(HEADER.x, HEADER.y);
  return (
    <rect
      x={corner.x - 2}
      y={corner.y - 2}
      width={HEADER.width * SCALE + 4}
      height={HEADER.height * SCALE + 4}
      rx={4}
      className="fill-background stroke-primary"
      strokeWidth={1.5}
    />
  );
}

function PinRow({ pin }: { pin: HeaderPin }) {
  const { x: cx, y: cy } = onDiagram(pin.x, pin.y);
  const style = KIND_STYLE[pin.kind];
  const left = pin.column === 0;
  const name = <tspan className={`font-mono ${style.label}`}>{pin.name}</tspan>;
  const button = pin.button && (
    <tspan fontSize={10} className="fill-primary font-semibold">
      {textSymbol(pin.button.symbol)} {pin.button.name}
    </tspan>
  );
  const labelX = left ? cx - LABEL_GAP : cx + LABEL_GAP;
  return (
    <g>
      <circle
        data-pin={pin.pin}
        cx={cx}
        cy={cy}
        r={RADIUS}
        className={style.pin}
      />
      <text
        x={cx}
        y={cy}
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={9.5}
        className={`font-mono ${style.number}`}
      >
        {pin.pin}
      </text>
      <text
        x={labelX}
        y={cy}
        textAnchor={left ? "end" : "start"}
        dominantBaseline="central"
        fontSize={11}
      >
        {left ? (
          <>
            {button}
            {button && " "}
            {name}
          </>
        ) : (
          <>
            {name}
            {button && " "}
            {button}
          </>
        )}
      </text>
      {pin.clock && (
        <ClockLabel
          wire={pin.clock}
          x={left ? labelX - CHIP.offset - CHIP.width : labelX + CHIP.offset}
          y={cy}
        />
      )}
    </g>
  );
}

/** "Uhr SDA" on the colour of its cable; the outline keeps black visible. */
function ClockLabel({ wire, x, y }: { wire: ClockWire; x: number; y: number }) {
  return (
    <>
      <rect
        x={x}
        y={y - CHIP.height / 2}
        width={CHIP.width}
        height={CHIP.height}
        rx={3}
        className={`stroke-foreground/50 ${wire.chip}`}
      />
      <text
        x={x + CHIP.width / 2}
        y={y}
        textAnchor="middle"
        dominantBaseline="central"
        fontSize={10}
        className={`font-semibold ${wire.text}`}
      >
        Uhr {wire.wire}
      </text>
    </>
  );
}

/** The pin as a sentence, for screen readers. */
function pinText(pin: HeaderPin): string {
  const button = pin.button
    ? `, Taste ${pin.button.symbol} ${pin.button.name}`
    : "";
  const clock = pin.clock
    ? `, Uhr ${pin.clock.wire}, Kabel ${pin.clock.colour}`
    : "";
  return `Pin ${pin.pin}: ${pin.name}${button}${clock}`;
}
