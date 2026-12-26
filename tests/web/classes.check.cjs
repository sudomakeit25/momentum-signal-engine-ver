// The web app's size and spacing classes, held against its own Tailwind: one that Tailwind does not know does nothing, and nobody is told.
//   node classes.check.cjs <frontend dir>    (run by tests/test_web_classes.py)
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");
const frontend = path.resolve(process.argv[2]);
const fromFrontend = require("module").createRequire(path.join(frontend, "package.json"));

const KINDS = "p|m|px|py|pt|pb|pl|pr|mx|my|mt|mb|ml|mr|gap|gap-x|gap-y|space-x|space-y|w|h|size|min-w|min-h|max-w|max-h|top|left|right|bottom|" +
  "inset|inset-x|inset-y|text|leading|rounded|border|grid-cols|col-span|row-span|z|opacity|duration";
const CLASS = new RegExp(`(?<![\\w\\-./])(?:[a-z-]+:)*-?(?:${KINDS})-(?:\\d+(?:\\.\\d+)?|xs|sm|md|lg|xl|[2-9]xl)(?:/\\d+)?(?![\\w\\-[.])`, "g");

/** The classes in a file's text, whatever quotes they stand in. */
const classesIn = (text) => [...text.matchAll(CLASS)].map(([name]) => name);

function sources(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const file = path.join(dir, e.name);
    return e.isDirectory() ? sources(file) : /\.tsx?$/.test(e.name) ? [file] : [];
  });
}

/** The classes of these that Tailwind makes no rule for. */
function unknown(classes) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "classes-"));
  try {
    fs.writeFileSync(path.join(dir, "in.css"), "@tailwind utilities;");
    fs.writeFileSync(path.join(dir, "page.html"), classes.map((c) => `<i class="${c}"></i>`).join("\n"));
    const r = spawnSync(process.execPath, [fromFrontend.resolve("tailwindcss/lib/cli.js"), "-i", path.join(dir, "in.css"),
      "--content", path.join(dir, "page.html"), "-o", path.join(dir, "out.css")], { cwd: frontend, encoding: "utf8" });
    if (r.status !== 0) throw new Error(r.stderr);
    const css = fs.readFileSync(path.join(dir, "out.css"), "utf8");
    const plain = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return classes.filter((c) => !new RegExp(`${plain(`.${c.replace(/[^\w-]/g, "\\$&")}`)}(?![\\w\\-\\\\])`).test(css));     // the whole name: z-5 is not z-50
  } finally {
    fs.rmSync(dir, { recursive: true });
  }
}

const used = new Map();
for (const file of sources(path.join(frontend, "src"))) {
  for (const name of classesIn(fs.readFileSync(file, "utf8"))) used.set(name, path.relative(frontend, file));
}
// Three that do not exist, one in each kind of quotes, so that a check that finds nothing is not taken for a clean one.
const made = classesIn("<a className=\"pt-18\"><b className='md:gap-13'><i className={cn(`z-5 ${x}`)}>");
if (made.length !== 3) throw new Error(`of three made up classes only these were found: ${made.join(", ")}`);
const wrong = unknown([...used.keys(), ...made.filter((c) => !used.has(c))]);
if (!made.every((c) => wrong.includes(c))) throw new Error("the check itself does not work");
const found = wrong.filter((c) => used.has(c)).map((c) => `${c} in ${used.get(c)}`);
if (used.size < 100) throw new Error(`only ${used.size} classes were found in the source`);
if (found.length) throw new Error(`Tailwind does not know: ${found.join(", ")}`);
console.log(`${used.size} classes known`);
