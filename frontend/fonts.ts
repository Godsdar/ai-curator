// Fonts are served as separate files. If they are imported from CSS, Bun embeds every
// face into the stylesheet, and the page stays blank until all of it has loaded.
const from = (family: string, file: string) =>
  `${import.meta.dir}/node_modules/@fontsource-variable/${family}/files/${family}-${file}-wght-normal.woff2`;

export const FONTS: Record<string, string> = {
  "/fonts/golos-cyrillic.woff2": from("golos-text", "cyrillic"),
  "/fonts/golos-latin.woff2": from("golos-text", "latin"),
  "/fonts/literata-cyrillic.woff2": from("literata", "cyrillic"),
  "/fonts/literata-latin.woff2": from("literata", "latin"),
};
