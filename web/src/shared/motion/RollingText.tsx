import * as m from "motion/react-m";
import { useState } from "react";
import { EASE_OUT } from "./tokens";

/**
 * A value that changes while one looks at it, e.g. "vor 12 s": the
 * characters between what stayed at the start and at the end rise in, so
 * "vor 9 s" to "vor 10 s" moves only "10". Plain text until the first
 * change.
 */
export function RollingText({ text }: { text: string }) {
  const [shown, setShown] = useState({ text, prev: null as string | null });
  if (shown.text !== text) setShown({ text, prev: shown.text });
  const { prev } = shown;
  if (prev === null) return text;
  const [start, end] = changed(prev, text);
  return (
    <span className="whitespace-nowrap">
      {[...text].map((char, i) =>
        char === " " || i < start || i >= end ? (
          char
        ) : (
          // A new key for each new character mounts it, which plays it.
          <RisingChar key={`${i}:${char}:${text}`} char={char} />
        ),
      )}
    </span>
  );
}

/** Where `next` differs from `prev`: past the common start, before the common end. */
function changed(prev: string, next: string): [number, number] {
  const shortest = Math.min(prev.length, next.length);
  let start = 0;
  while (start < shortest && prev[start] === next[start]) start++;
  let tail = 0;
  while (
    tail < shortest - start &&
    prev[prev.length - 1 - tail] === next[next.length - 1 - tail]
  ) {
    tail++;
  }
  return [start, next.length - tail];
}

function RisingChar({ char }: { char: string }) {
  return (
    <m.span
      className="inline-block"
      initial={{ y: "0.45em", opacity: 0, filter: "blur(2px)" }}
      animate={{ y: 0, opacity: 1, filter: "blur(0px)" }}
      transition={{ duration: 0.4, ease: EASE_OUT }}
    >
      {char}
    </m.span>
  );
}
