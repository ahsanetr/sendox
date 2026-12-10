"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

/** Something that eases into place the first time it is scrolled into view.
 *
 *  Kept small on purpose: twelve pixels and a fade, once. An interface people
 *  work in all day should feel settled, and anything that moves each time it
 *  is seen stops being pleasant by the third visit.
 *
 *  Shown at once, without moving, for anyone whose system asks for reduced
 *  motion, and wherever the browser cannot tell us what is in view — content
 *  that might never appear is a worse fault than content that does not glide.
 */
export function Reveal({
  children,
  delay = 0,
  className = "",
}: {
  children: ReactNode;
  /** Milliseconds to wait, so a column of things arrives in order. */
  delay?: number;
  className?: string;
}) {
  const element = useRef<HTMLDivElement>(null);
  const [seen, setSeen] = useState(false);

  useEffect(() => {
    const node = element.current;
    if (!node) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || typeof IntersectionObserver === "undefined") {
      const timer = window.setTimeout(() => setSeen(true), 0);
      return () => window.clearTimeout(timer);
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setSeen(true);
          observer.disconnect();
        }
      },
      // A little before it is fully on screen, so it has arrived by the time
      // the eye gets there.
      { rootMargin: "0px 0px -6% 0px", threshold: 0.05 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={element}
      className={`reveal ${seen ? "is-seen" : ""} ${className}`}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}
