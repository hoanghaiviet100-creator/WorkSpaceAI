import type { ReactNode } from "react";

const GREEK_AND_SYMBOLS: Record<string, string> = {
  alpha: "α",
  beta: "β",
  gamma: "γ",
  delta: "δ",
  epsilon: "ε",
  varepsilon: "ε",
  zeta: "ζ",
  eta: "η",
  theta: "θ",
  vartheta: "ϑ",
  iota: "ι",
  kappa: "κ",
  lambda: "λ",
  mu: "μ",
  nu: "ν",
  xi: "ξ",
  pi: "π",
  rho: "ρ",
  sigma: "σ",
  tau: "τ",
  upsilon: "υ",
  phi: "φ",
  varphi: "φ",
  chi: "χ",
  psi: "ψ",
  omega: "ω",
  Gamma: "Γ",
  Delta: "Δ",
  Theta: "Θ",
  Lambda: "Λ",
  Xi: "Ξ",
  Pi: "Π",
  Sigma: "Σ",
  Upsilon: "Υ",
  Phi: "Φ",
  Psi: "Ψ",
  Omega: "Ω",
  sum: "∑",
  prod: "∏",
  int: "∫",
  oint: "∮",
  partial: "∂",
  nabla: "∇",
  infty: "∞",
  pm: "±",
  mp: "∓",
  times: "×",
  div: "÷",
  cdot: "·",
  star: "⋆",
  le: "≤",
  leq: "≤",
  ge: "≥",
  geq: "≥",
  ne: "≠",
  neq: "≠",
  approx: "≈",
  equiv: "≡",
  sim: "∼",
  propto: "∝",
  to: "→",
  rightarrow: "→",
  leftarrow: "←",
  leftrightarrow: "↔",
  Rightarrow: "⇒",
  Leftarrow: "⇐",
  Leftrightarrow: "⇔",
  implies: "⇒",
  iff: "⇔",
  forall: "∀",
  exists: "∃",
  nexists: "∄",
  in: "∈",
  notin: "∉",
  ni: "∋",
  subset: "⊂",
  subseteq: "⊆",
  supset: "⊃",
  supseteq: "⊇",
  cup: "∪",
  cap: "∩",
  emptyset: "∅",
  varnothing: "∅",
  land: "∧",
  lor: "∨",
  neg: "¬",
  lnot: "¬",
  deg: "°",
  circ: "∘",
  angle: "∠",
  perp: "⊥",
  parallel: "∥",
  cdots: "⋯",
  ldots: "…",
  vdots: "⋮",
  ddots: "⋱",
  quad: "\u2003",
  qquad: "\u2003\u2003",
};

function readBraced(src: string, start: number): { value: string; next: number } | null {
  if (start >= src.length || src[start] !== "{") return null;
  let depth = 0;
  for (let i = start; i < src.length; i++) {
    if (src[i] === "\\" && i + 1 < src.length) {
      i++;
      continue;
    }
    if (src[i] === "{") depth++;
    else if (src[i] === "}") {
      depth--;
      if (depth === 0) {
        return { value: src.slice(start + 1, i), next: i + 1 };
      }
    }
  }
  return null;
}

function readBracketed(src: string, start: number): { value: string; next: number } | null {
  if (start >= src.length || src[start] !== "[") return null;
  let depth = 0;
  for (let i = start; i < src.length; i++) {
    if (src[i] === "[") depth++;
    else if (src[i] === "]") {
      depth--;
      if (depth === 0) {
        return { value: src.slice(start + 1, i), next: i + 1 };
      }
    }
  }
  return null;
}

function readArgOrToken(src: string, start: number): { value: string; next: number } {
  let i = start;
  while (i < src.length && src[i] === " ") i++;
  if (i >= src.length) return { value: "", next: i };
  if (src[i] === "{") {
    const braced = readBraced(src, i);
    if (braced) return braced;
  }
  if (src[i] === "\\") {
    const m = /^\\[A-Za-z]+/.exec(src.slice(i));
    if (m) return { value: m[0], next: i + m[0].length };
    return { value: src.slice(i, i + 2), next: i + 2 };
  }
  return { value: src[i], next: i + 1 };
}

function renderMatrixEnv(envName: string, body: string, keyPrefix: string): ReactNode {
  const rows = body
    .split(/\\\\/)
    .map((r) => r.trim())
    .filter(Boolean);
  const leftDelim = envName.includes("pmatrix")
    ? "("
    : envName.includes("bmatrix")
      ? "["
      : envName.includes("vmatrix") || envName.includes("Vmatrix")
        ? "|"
        : envName.includes("Bmatrix")
          ? "{"
          : "";
  const rightDelim = envName.includes("pmatrix")
    ? ")"
    : envName.includes("bmatrix")
      ? "]"
      : envName.includes("vmatrix") || envName.includes("Vmatrix")
        ? "|"
        : envName.includes("Bmatrix")
          ? "}"
          : "";
  return (
    <span key={keyPrefix} className="math-matrix-wrap">
      {leftDelim && <span className="math-delim" aria-hidden="true">{leftDelim}</span>}
      <span className="math-matrix">
        {rows.map((row, rIdx) => (
          <span key={`${keyPrefix}-r-${rIdx}`} className="math-matrix-row">
            {row.split("&").map((cell, cIdx) => (
              <span key={`${keyPrefix}-c-${rIdx}-${cIdx}`} className="math-matrix-cell">
                {renderTexTokens(cell.trim(), `${keyPrefix}-${rIdx}-${cIdx}`)}
              </span>
            ))}
          </span>
        ))}
      </span>
      {rightDelim && <span className="math-delim" aria-hidden="true">{rightDelim}</span>}
    </span>
  );
}

function renderTexTokens(tex: string, keyPrefix: string, depth = 0): ReactNode[] {
  if (depth > 16) return [tex];
  const nodes: ReactNode[] = [];
  let i = 0;
  let k = 0;

  while (i < tex.length) {
    const ch = tex[i];

    // Check matrices or environments: \begin{env}...\end{env}
    if (tex.startsWith("\\begin{", i)) {
      const envArg = readBraced(tex, i + 6);
      if (envArg) {
        const endTag = `\\end{${envArg.value}}`;
        const endIdx = tex.indexOf(endTag, envArg.next);
        if (endIdx !== -1) {
          const inner = tex.slice(envArg.next, endIdx);
          nodes.push(renderMatrixEnv(envArg.value, inner, `${keyPrefix}-env-${k++}`));
          i = endIdx + endTag.length;
          continue;
        }
      }
    }

    // \left / \right delimiter keywords: skip keyword and let delimiter render naturally
    if (tex.startsWith("\\left", i) && !/[A-Za-z]/.test(tex[i + 5] || "")) {
      i += 5;
      continue;
    }
    if (tex.startsWith("\\right", i) && !/[A-Za-z]/.test(tex[i + 6] || "")) {
      i += 6;
      continue;
    }

    // \frac{a}{b} or \dfrac{a}{b} or \tfrac{a}{b}
    const fracMatch = /^\\(?:d|t)?frac(?=[\s{])/.exec(tex.slice(i));
    if (fracMatch) {
      let cursor = i + fracMatch[0].length;
      while (cursor < tex.length && tex[cursor] === " ") cursor++;
      const num = readBraced(tex, cursor);
      if (num) {
        let denCursor = num.next;
        while (denCursor < tex.length && tex[denCursor] === " ") denCursor++;
        const den = readBraced(tex, denCursor);
        if (den) {
          nodes.push(
            <span key={`${keyPrefix}-frac-${k++}`} className="math-frac">
              <span className="math-frac-num">
                {renderTexTokens(num.value, `${keyPrefix}-fn-${k}`, depth + 1)}
              </span>
              <span className="math-frac-den">
                {renderTexTokens(den.value, `${keyPrefix}-fd-${k}`, depth + 1)}
              </span>
            </span>,
          );
          i = den.next;
          continue;
        }
      }
    }

    // \sqrt[n]{x} or \sqrt{x}
    if (tex.startsWith("\\sqrt", i) && !/[A-Za-z]/.test(tex[i + 5] || "")) {
      let cursor = i + 5;
      while (cursor < tex.length && tex[cursor] === " ") cursor++;
      const opt = readBracketed(tex, cursor);
      if (opt) {
        cursor = opt.next;
        while (cursor < tex.length && tex[cursor] === " ") cursor++;
      }
      const rad = readArgOrToken(tex, cursor);
      nodes.push(
        <span key={`${keyPrefix}-sqrt-${k++}`} className="math-sqrt">
          {opt && <sup className="math-sqrt-deg">{renderTexTokens(opt.value, `${keyPrefix}-sd-${k}`, depth + 1)}</sup>}
          <span className="math-sqrt-sign" aria-hidden="true">√</span>
          <span className="math-sqrt-rad">
            {renderTexTokens(rad.value, `${keyPrefix}-sr-${k}`, depth + 1)}
          </span>
        </span>,
      );
      i = rad.next;
      continue;
    }

    // \text{...}, \mathrm{...}, \mathbf{...}, \operatorname{...}, \overline{...}
    const textCmd = /^\\(text|mathrm|mathbf|mathit|mathsf|operatorname|overline|hat|bar|vec)(?=[\s{])/.exec(tex.slice(i));
    if (textCmd) {
      let cursor = i + textCmd[0].length;
      while (cursor < tex.length && tex[cursor] === " ") cursor++;
      const arg = readBraced(tex, cursor);
      if (arg) {
        const cmd = textCmd[1];
        if (cmd === "overline") {
          nodes.push(
            <span key={`${keyPrefix}-ol-${k++}`} className="math-overline">
              {renderTexTokens(arg.value, `${keyPrefix}-ol-${k}`, depth + 1)}
            </span>,
          );
        } else if (cmd === "mathbf") {
          nodes.push(
            <strong key={`${keyPrefix}-bf-${k++}`}>
              {renderTexTokens(arg.value, `${keyPrefix}-bf-${k}`, depth + 1)}
            </strong>,
          );
        } else if (cmd === "text" || cmd === "mathrm" || cmd === "operatorname" || cmd === "mathsf") {
          nodes.push(
            <span key={`${keyPrefix}-tx-${k++}`} className="math-text">
              {arg.value}
            </span>,
          );
        } else {
          nodes.push(
            <span key={`${keyPrefix}-sym-${k++}`}>
              {renderTexTokens(arg.value, `${keyPrefix}-sym-${k}`, depth + 1)}
            </span>,
          );
        }
        i = arg.next;
        continue;
      }
    }

    // Named command: \lim, \log, \sin, \cos, \tan, \max, \min or symbol in GREEK_AND_SYMBOLS
    if (ch === "\\") {
      const cmdMatch = /^\\([A-Za-z]+)/.exec(tex.slice(i));
      if (cmdMatch) {
        const name = cmdMatch[1];
        i += cmdMatch[0].length;
        if (name in GREEK_AND_SYMBOLS) {
          nodes.push(GREEK_AND_SYMBOLS[name]);
        } else if (["lim", "log", "ln", "exp", "sin", "cos", "tan", "cot", "sec", "csc", "max", "min", "sup", "inf", "argmax", "argmin", "det", "mod", "gcd"].includes(name)) {
          nodes.push(
            <span key={`${keyPrefix}-fn-${k++}`} className="math-op">
              {name}
            </span>,
          );
        } else {
          nodes.push(name);
        }
        continue;
      }
      // Escaped spacing / literal chars: \, \; \: \{ \} \% \$
      const nextChar = tex[i + 1];
      if (nextChar === "," || nextChar === ";" || nextChar === ":") {
        nodes.push("\u2009");
        i += 2;
        continue;
      }
      if (nextChar) {
        nodes.push(nextChar);
        i += 2;
        continue;
      }
    }

    // Grouping braces {...}
    if (ch === "{") {
      const grp = readBraced(tex, i);
      if (grp) {
        nodes.push(
          <span key={`${keyPrefix}-grp-${k++}`}>
            {renderTexTokens(grp.value, `${keyPrefix}-grp-${k}`, depth + 1)}
          </span>,
        );
        i = grp.next;
        continue;
      }
    }

    // Superscript ^ and Subscript _
    if (ch === "^") {
      const arg = readArgOrToken(tex, i + 1);
      nodes.push(
        <sup key={`${keyPrefix}-sup-${k++}`} className="math-sup">
          {renderTexTokens(arg.value, `${keyPrefix}-sup-${k}`, depth + 1)}
        </sup>,
      );
      i = arg.next;
      continue;
    }
    if (ch === "_") {
      const arg = readArgOrToken(tex, i + 1);
      nodes.push(
        <sub key={`${keyPrefix}-sub-${k++}`} className="math-sub">
          {renderTexTokens(arg.value, `${keyPrefix}-sub-${k}`, depth + 1)}
        </sub>,
      );
      i = arg.next;
      continue;
    }

    // Plain character span accumulation
    let end = i + 1;
    while (
      end < tex.length &&
      !"\\{}^_".includes(tex[end])
    ) {
      end++;
    }
    nodes.push(tex.slice(i, end));
    i = end;
  }

  return nodes;
}

export function hasBalancedBraces(src: string): boolean {
  let depth = 0;
  for (let i = 0; i < src.length; i++) {
    if (src[i] === "\\" && i + 1 < src.length) {
      i++;
      continue;
    }
    if (src[i] === "{") depth++;
    else if (src[i] === "}") {
      depth--;
      if (depth < 0) return false;
    }
  }
  return depth === 0;
}

export function MathFormula({
  tex,
  display = false,
}: {
  tex: string;
  display?: boolean;
}) {
  const trimmed = tex.trim();
  const valid = Boolean(trimmed) && hasBalancedBraces(trimmed);
  let content: ReactNode;
  if (!valid) {
    content = <code>{trimmed}</code>;
  } else {
    try {
      content = renderTexTokens(trimmed, display ? "blk" : "inl");
    } catch {
      content = <code>{trimmed}</code>;
    }
  }

  if (display) {
    return (
      <div className="math-block" role="math" aria-label={trimmed}>
        {content}
      </div>
    );
  }
  return (
    <span className="math-inline" role="math" aria-label={trimmed}>
      {content}
    </span>
  );
}
