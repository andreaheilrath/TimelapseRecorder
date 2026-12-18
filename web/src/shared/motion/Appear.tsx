import * as m from "motion/react-m";
import { type ReactNode, useContext } from "react";
import { EASE_OUT, PageEnterContext } from "./tokens";

/**
 * Rises 6 px into place as it appears, on the first load and with its tab;
 * `index` staggers siblings by 30 ms. A page pushed or popped arrives as
 * one piece, so its parts stay still.
 */
export function Appear({
  index = 0,
  className,
  children,
}: {
  index?: number;
  className?: string;
  children: ReactNode;
}) {
  const enter = useContext(PageEnterContext);
  const rise = enter === "first" || enter === "fade";
  return (
    <m.div
      className={className}
      initial={rise ? { opacity: 0, y: 6 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: 0.36,
        ease: EASE_OUT,
        delay: Math.min(index, 8) * 0.03,
      }}
    >
      {children}
    </m.div>
  );
}
