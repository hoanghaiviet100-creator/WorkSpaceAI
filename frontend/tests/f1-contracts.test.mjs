import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const jsxCache = new Map();
function loadTsx(name) {
  if (jsxCache.has(name)) return jsxCache.get(name);
  const src = readFileSync(resolve("src", name + ".tsx"), "utf8");
  const js = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  }).outputText;
  return js;
}

const tsModules = new Map();
function tsUrl(name) {
  if (tsModules.has(name)) return tsModules.get(name);
  let src = readFileSync(resolve("src", name + ".ts"), "utf8").replaceAll(
    "import.meta.env",
    '({ VITE_API_ENABLED: "true" })',
  );
  let out = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  out = out.replace(/from "\.\/([^".]+)"/g, (_, dep) => `from "${tsUrl(dep)}"`);
  const url = "data:text/javascript;base64," + Buffer.from(out).toString("base64");
  tsModules.set(name, url);
  return url;
}

test("api.ts exports request and F1 Chat.tsx consumes answer, errors, conflicts, and math", async () => {
  const api = await import(tsUrl("api"));
  assert.equal(typeof api.request, "function");

  const chatSrc = readFileSync(resolve("src/Chat.tsx"), "utf8");
  assert.match(chatSrc, /response\.status === "PROVIDER_ERROR"/);
  assert.match(chatSrc, /response\.status === "CLARIFICATION_NEEDED"/);
  assert.match(chatSrc, /response\.answer \?\? response\.summary \?\? response\.message/);
  assert.match(chatSrc, /response\.partial_evidence/);
  assert.match(chatSrc, /response\.conflicts/);
  assert.doesNotMatch(chatSrc, /Phạm Gia Khiêm/);
  assert.doesNotMatch(chatSrc, />\s*GK\s*</);
});

test("math-renderer renders fractions, roots, matrices, superscripts and falls back on malformed LaTeX", async () => {
  const js = loadTsx("math-renderer").replace(
    /import \{ jsx as _jsx(?:, jsxs as _jsxs)? \} from "react\/jsx-runtime";/,
    "",
  );
  assert.ok(js.includes("math-frac"));
  assert.ok(js.includes("math-sqrt"));
  assert.ok(js.includes("math-matrix"));

  const runtime = await import("react/jsx-runtime");
  const mod = await import(
    "data:text/javascript;base64," +
      Buffer.from(
        loadTsx("math-renderer").replace(
          /from "react\/jsx-runtime"/g,
          `from "${new URL(import.meta.resolve("react/jsx-runtime")).href}"`,
        ),
      ).toString("base64")
  );
  assert.equal(mod.hasBalancedBraces("\\frac{a}{b}"), true);
  assert.equal(mod.hasBalancedBraces("\\frac{a}{b"), false);

  const html = renderToStaticMarkup(
    React.createElement(mod.MathFormula, {
      tex: "\\frac{\\sqrt{x^2 + 1}}{2} + \\Delta \\ge 0",
      display: true,
    }),
  );
  assert.match(html, /class="math-block"/);
  assert.match(html, /class="math-frac"/);
  assert.match(html, /class="math-sqrt"/);
  assert.match(html, /Δ/);
  assert.match(html, /≥/);

  const badHtml = renderToStaticMarkup(
    React.createElement(mod.MathFormula, {
      tex: "\\frac{broken",
      display: false,
    }),
  );
  assert.match(badHtml, /<code>\\frac\{broken<\/code>/);
});
