// One config for the whole card toolchain under Vite+ (`vp`): build (Vite 8
// library mode on Rolldown), test (Vitest), lint + type-check (Oxlint with
// tsgolint) and format (Oxfmt).
//
// Decorators are deliberately not configured here. Rolldown reads
// tsconfig.json itself and turns on Lit's legacy (experimental) decorators
// from it.
import { defineConfig } from "vite-plus";

import stripCssComments from "./scripts/strip-css-comments.mjs";

// MUST be a legal comment — `/*! ... */` — not `//`. The minifier strips
// ordinary comments including a `//` banner, silently. `comments: { legal:
// true }` below is the other half of the same requirement.
const banner =
  "/*! Tankstellen Austria Card — bundled by Rolldown. Edit sources in src/, then `npm run build`. */";

// Dev vs prod comes from Vite's mode, not from a watch env var: `npm run dev`
// passes `--mode development`, a plain `vp build` is production.
export default defineConfig(({ command, mode }) => {
  const dev = mode === "development";
  return {
    // Lit css templates are string data to the minifier, so their comments
    // and indentation would ship. Production builds only.
    plugins: [command === "build" && !dev && stripCssComments()].filter(Boolean),
    build: {
      // Library mode: one ES module, no index.html, no hashed file name.
      lib: {
        entry: "src/tankstellen-austria-card.ts",
        formats: ["es"],
        fileName: () => "tankstellen-austria-card.js",
      },
      outDir: "custom_components/tankstellen_austria/www",
      // www/ sits inside the integration package; never let Vite wipe it.
      emptyOutDir: false,
      copyPublicDir: false,
      target: "es2022",
      sourcemap: dev,
      rolldownOptions: {
        output: {
          banner,
          // HACS users get a single .js file, not a chunked dist/; the editor
          // is in it through the card's static import.
          codeSplitting: false,
          comments: { legal: true },
          // Set on the Rolldown output, not `build.minify`: Vite's library
          // mode skips whitespace minification for ES output, which grows the
          // bundle silently.
          minify: dev
            ? false
            : {
                // Keep console.* — do NOT flip this to true. The card's console
                // calls are its only client-side failure signal: most sit in
                // catch blocks where dropping the call turns a caught error
                // into a silent one, and the console.info version banner is
                // how you confirm which bundle the browser actually loaded.
                // dropConsole is all-or-nothing, so keeping warn/error means
                // keeping everything.
                compress: { dropConsole: false },
                mangle: true,
                codegen: true,
              },
        },
      },
    },
    fmt: {
      // Leave Lit html/css templates alone. Formatting them rewrites the
      // whitespace inside rendered elements, which changes the DOM.
      embeddedLanguageFormatting: "off",
      // Skip the integration package (Python side plus the built bundle),
      // Markdown, workflow YAML under .github/, root TOML and any Vitest
      // snapshots. Everything else, root JSON/YAML and this file included,
      // is formatted.
      ignorePatterns: [
        "custom_components/**",
        "**/*.md",
        ".github/**",
        "*.toml",
        "**/__snapshots__/**",
      ],
    },
    lint: {
      ignorePatterns: ["custom_components/**/www/**"],
      // Oxlint's default plugins plus vitest; listing plugins replaces the
      // defaults, so all four are named.
      plugins: ["typescript", "unicorn", "oxc", "vitest"],
      jsPlugins: [{ name: "vite-plus", specifier: "vite-plus/oxlint-plugin" }],
      rules: {
        "vite-plus/prefer-vite-plus-imports": "error",
        // Opt-in rules from the `suspicious` category; the rest of that
        // category is mostly noise for Lit code (e.g. `_private` names).
        "typescript/no-unnecessary-type-assertion": "error",
        "eslint/no-shadow": "error",
        "unicorn/no-array-sort": "error",
        // Test hygiene, from the vitest plugin listed above: a committed
        // .only or .skip quietly drops tests, a test without an assertion
        // passes whatever the code does, and a duplicate title makes a
        // failure ambiguous to read.
        "vitest/no-focused-tests": "error",
        "vitest/no-disabled-tests": "error",
        "vitest/no-identical-title": "error",
        "vitest/expect-expect": "error",
        "vitest/no-standalone-expect": "error",
        "vitest/no-conditional-expect": "error",
        "vitest/no-commented-out-tests": "error",
        "vitest/valid-title": "error",
        // expect(value, message) is Vitest API; the rule's default of one
        // argument is Jest's.
        "vitest/valid-expect": ["error", { maxArgs: 2 }],
        // On by default with the plugin; wants a type on every vi.fn().
        // About 60 untyped mocks across the portfolio, no bug behind any.
        "vitest/require-mock-type-parameters": "off",
      },
      // typeCheck makes `vp check` report tsc's errors (strict tsconfig
      // included), so it can stand in for `tsc --noEmit`.
      // denyWarnings: a warning fails `vp check` (and CI) instead of
      // scrolling past with exit 0.
      options: {
        typeAware: true,
        typeCheck: true,
        denyWarnings: true,
        reportUnusedDisableDirectives: "error",
      },
    },
  };
});
