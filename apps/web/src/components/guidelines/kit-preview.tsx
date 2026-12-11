"use client";

import type { CSSProperties } from "react";

import type { BrandKit } from "@/lib/api";

/** A sample email drawn from the kit, redrawn on every keystroke.
 *
 *  This is a sketch, not a render. It lays the same tokens out the way the
 *  email blocks do — bar, logo, hero, products, reassurance, closing band,
 *  footer — so a change to a colour or a font shows where it lands. It does
 *  not go through MJML, so it cannot show what Outlook will do to a rounded
 *  button, and the screen says so beside it.
 *
 *  Inline styles on purpose. Everything here is the merchant's value, not
 *  ours, and none of it may pick up the app's own tokens by accident.
 */

const SAMPLE_USPS = [
  { lead: "Free delivery", detail: "on every order", glyph: "" },
  { lead: "Easy returns", detail: "within 30 days", glyph: "" },
  { lead: "Secure checkout", detail: "pay your way", glyph: "" },
];

export type PreviewDevice = "desktop" | "phone";

export function KitPreview({
  kit,
  device = "desktop",
  scale = 0.6,
}: {
  kit: BrandKit;
  /** A phone shows the email at a phone's width, with the phone's headline size. */
  device?: PreviewDevice;
  /** How far the email is zoomed to fit the room it is shown in. */
  scale?: number;
}) {
  const phone = device === "phone";
  const side = phone ? 20 : 40;
  const c = kit.colors;
  const t = kit.type;
  const b = kit.button;

  const body = `${quote(t.family)}, ${t.fallback}`;
  const heading =
    t.heading_family && t.heading_family !== t.family
      ? `${quote(t.heading_family)}, ${t.heading_fallback ?? t.fallback}`
      : body;
  const italic = t.heading_italic ? "italic" : "normal";

  const button: CSSProperties = {
    display: "inline-block",
    background: c.button_bg,
    color: c.button_text,
    borderRadius: b.radius === "0" ? 0 : b.radius,
    padding: b.inner_padding,
    fontSize: b.font_size,
    fontWeight: Number(b.font_weight) || 600,
    letterSpacing: b.letter_spacing,
    textTransform: b.uppercase ? "uppercase" : "none",
    lineHeight: 1.2,
  };
  const eyebrow: CSSProperties = {
    fontSize: t.eyebrow_size,
    letterSpacing: t.eyebrow_tracking,
    textTransform: "uppercase",
    fontWeight: 500,
  };
  const h2: CSSProperties = {
    fontFamily: heading,
    fontStyle: italic,
    fontSize: t.heading_size,
    lineHeight: t.heading_line_height,
    letterSpacing: t.heading_tracking,
    margin: 0,
    fontWeight: 400,
  };

  const usps = kit.usps.length > 0 ? kit.usps : SAMPLE_USPS;
  const logoWidth = kit.logo_width;

  return (
    <div
      // The email is 600px wide; the column it is shown in is not. `zoom`
      // scales layout as well as pixels, so the frame's height follows.
      style={{ zoom: scale, background: c.canvas, padding: "24px 0" }}
      aria-label="Sample email using your brand guidelines"
      role="img"
    >
      <div
        style={{
          width: phone ? 375 : 600,
          margin: "0 auto",
          background: c.bg,
          color: c.text,
          fontFamily: body,
          fontSize: t.body_size,
          lineHeight: 1.5,
          textAlign: "center",
        }}
      >
        {kit.announcement.trim() && (
          <div
            style={{
              background: c.primary,
              color: c.on_primary,
              padding: "8px 16px",
              fontSize: "0.625rem",
              letterSpacing: t.eyebrow_tracking,
              textTransform: "uppercase",
              fontWeight: 500,
            }}
          >
            {kit.announcement}
          </div>
        )}

        <div style={{ padding: `22px ${side}px` }}>
          {kit.logo_url ? (
            // eslint-disable-next-line @next/next/no-img-element -- a merchant's own URL, on any host
            <img
              src={kit.logo_url}
              alt={kit.name}
              style={{ width: logoWidth, maxWidth: "70%", height: "auto" }}
            />
          ) : (
            <span style={{ fontFamily: heading, fontSize: "1.5rem", letterSpacing: "0.5px" }}>
              {kit.name}
            </span>
          )}
        </div>

        {/* The hero. A photograph in a real email; the brand colour here,
            which is the surface the headline's colour was chosen against. */}
        <div style={{ background: c.primary, color: c.on_primary, padding: phone ? `48px ${side}px` : `64px ${side}px` }}>
          <div style={{ ...eyebrow, color: c.on_primary_muted, paddingBottom: 14 }}>
            New this week
          </div>
          <div
            style={{
              fontFamily: heading,
              fontStyle: italic,
              fontSize: phone ? t.hero_size_mobile : t.hero_size,
              lineHeight: t.hero_line_height,
              letterSpacing: t.hero_tracking,
              paddingBottom: 16,
            }}
          >
            A headline in your heading style
          </div>
          <div style={{ paddingBottom: 24, color: c.on_primary }}>
            A line of supporting text sits under it.
          </div>
          <span style={{ ...button, background: c.on_primary, color: c.primary }}>
            Shop now
          </span>
        </div>

        <div style={{ padding: `44px ${side}px 12px` }}>
          <div style={{ ...eyebrow, color: c.muted, paddingBottom: 14 }}>Picked for you</div>
          <h4 style={{ ...h2, color: c.text, paddingBottom: 16 }}>A section heading</h4>
          <p
            style={{
              margin: 0,
              color: c.body,
              fontSize: t.body_size,
              lineHeight: t.body_line_height,
            }}
          >
            This is your body text. Most of an email is written in it, so it
            should be comfortable to read in a couple of sentences like these.
          </p>
        </div>

        <div style={{ display: "flex", gap: 16, padding: `24px ${side}px 40px` }}>
          {[
            { name: "First product", price: "€48", was: "€60" },
            { name: "Second product", price: "€72", was: "" },
          ].map((product) => (
            <div key={product.name} style={{ flex: 1 }}>
              <div style={{ background: c.tile, height: 190, display: "grid", placeItems: "center" }}>
                <div
                  style={{
                    width: 84,
                    height: 110,
                    borderRadius: 6,
                    background: c.bg,
                    border: `1px solid ${c.swatch_border}`,
                  }}
                />
              </div>
              <div style={{ padding: "14px 0 4px", color: c.text, fontWeight: 500 }}>
                {product.name}
              </div>
              <div style={{ fontSize: t.meta_size, paddingBottom: 14 }}>
                {product.was ? (
                  <>
                    <span style={{ color: c.sale, fontWeight: 600 }}>{product.price}</span>{" "}
                    <span style={{ color: c.was, textDecoration: "line-through" }}>
                      {product.was}
                    </span>
                  </>
                ) : (
                  <span style={{ color: c.muted }}>{product.price}</span>
                )}
              </div>
              <span style={button}>Buy now</span>
            </div>
          ))}
        </div>

        <div style={{ background: c.tile, display: "flex", padding: "26px 24px" }}>
          {usps.slice(0, 3).map((usp, index) => (
            <div key={index} style={{ flex: 1, padding: "0 8px", fontSize: t.meta_size }}>
              <div style={{ color: c.text, paddingBottom: 6 }}>
                {usp.glyph || (
                  <span
                    style={{
                      display: "inline-block",
                      width: 18,
                      height: 1,
                      background: c.text,
                      verticalAlign: "middle",
                    }}
                  />
                )}
              </div>
              <div style={{ color: c.text, fontWeight: 600 }}>{usp.lead}</div>
              {usp.detail && <div style={{ color: c.muted }}>{usp.detail}</div>}
            </div>
          ))}
        </div>

        <div style={{ background: c.primary, color: c.on_primary, padding: `48px ${side}px` }}>
          <div style={{ ...eyebrow, color: c.on_primary_muted, paddingBottom: 10 }}>
            Before you go
          </div>
          <h4 style={{ ...h2, color: c.on_primary, paddingBottom: 22 }}>
            The closing message
          </h4>
          <span
            style={{
              ...button,
              background: c.on_primary,
              color: c.primary,
              borderRadius: b.closing_radius === "0" ? 0 : b.closing_radius,
              padding: b.closing_inner_padding,
            }}
          >
            Take a look
          </span>
        </div>

        <div
          style={{
            background: c.primary,
            color: c.on_primary_muted,
            borderTop: `1px solid ${c.on_primary_faint}`,
            padding: `28px ${side}px 32px`,
            fontSize: "0.75rem",
          }}
        >
          <div style={{ paddingBottom: 14 }}>
            {kit.logo_on_dark_url ? (
              // eslint-disable-next-line @next/next/no-img-element -- a merchant's own URL, on any host
              <img
                src={kit.logo_on_dark_url}
                alt={kit.name}
                style={{ width: logoWidth, maxWidth: "60%", height: "auto" }}
              />
            ) : (
              <span style={{ fontFamily: heading, fontSize: "1.125rem", color: c.on_primary }}>
                {kit.name}
              </span>
            )}
          </div>
          {kit.footer_links.length > 0 && (
            <div style={{ paddingBottom: 12 }}>
              {kit.footer_links.map((link, index) => (
                <span key={index} style={{ padding: "0 8px", textDecoration: "underline" }}>
                  {link.label || "Link"}
                </span>
              ))}
            </div>
          )}
          {kit.footer_note && <div style={{ paddingBottom: 8 }}>{kit.footer_note}</div>}
          <div style={{ color: c.on_primary_faint }}>
            <span style={{ textDecoration: "underline" }}>Unsubscribe</span>
            {kit.legal ? ` · ${kit.legal}` : ""}
          </div>
        </div>
      </div>
    </div>
  );
}

/** A family name with a space in it needs quoting in a font stack. */
const quote = (family: string) => (/\s/.test(family) ? `'${family}'` : family);
