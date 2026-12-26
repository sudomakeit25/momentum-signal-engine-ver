// What the page checks in this folder share: TypeScript and TSX compiled in
// memory on the way in ("@/" is frontend/src), and a few ways of reading what
// React's server renderer drew. The web app has no test runner of its own.
const fs = require("fs");
const path = require("path");
const Module = require("module");

module.exports = function open(frontendDir) {
  const frontend = path.resolve(frontendDir || "");
  const fromFrontend = Module.createRequire(path.join(frontend, "package.json"));
  const ts = fromFrontend("typescript");
  const loaded = new Map();

  function sourceFile(base) {
    for (const ext of ["", ".ts", ".tsx"]) {
      if (fs.existsSync(base + ext) && fs.statSync(base + ext).isFile()) return base + ext;
    }
    throw new Error(`no source file for ${base}`);
  }

  /** `instead`, when given, replaces the named imports of this one file, and the file is not kept. */
  function load(file, instead = null) {
    if (!instead && loaded.has(file)) return loaded.get(file).exports;
    const js = ts.transpileModule(fs.readFileSync(file, "utf8"), {
      fileName: file,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    }).outputText;
    const mod = { exports: {} };
    if (!instead) loaded.set(file, mod);
    const req = (name) => {
      if (instead && Object.prototype.hasOwnProperty.call(instead, name)) return instead[name];
      if (name.startsWith("@/")) return load(sourceFile(path.join(frontend, "src", name.slice(2))));
      if (name.startsWith(".")) return load(sourceFile(path.resolve(path.dirname(file), name)));
      return fromFrontend(name);
    };
    new Function("module", "exports", "require", js)(mod, mod.exports, req);
    return mod.exports;
  }

  const plain = (html) => html.replace(/<[^>]*>/g, "\u0001").replace(/\u0001+/g, " ").replace(/&amp;/g, "&").replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/ {2,}/g, " ").trim();
  const parts = (html, name) => [...html.matchAll(new RegExp(`<li[^>]*data-part="${name}"[^>]*>(.*?)</li>`, "gs"))].map((m) => m[1]);
  /** A menu file's entries for one address, as the source has them. */
  const entries = (file, href) => fs.readFileSync(path.join(frontend, "src", file), "utf8").split("\n")
    .filter((line) => line.includes(`href: "${href}"`)).map((line) => line.trim());

  return { frontend, fromFrontend, load, plain, parts, entries, src: (...p) => path.join(frontend, "src", ...p) };
};
