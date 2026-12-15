import type { NumberChange, NumberSeen } from "../api";

// The number guard: a change that adds, removes or alters a number in the LaTeX
// sources is shown with those numbers, and is only taken once the author ticks
// "numbers checked". Rewording leaves every number alone and needs no tick.

export function needsNumbers(n?: NumberChange | null): boolean {
  return !!n?.changed;
}

function Seen({ x, sign }: { x: NumberSeen; sign: "−" | "+" }) {
  return (
    <li>
      <span className={sign === "−" ? "num-gone" : "num-new"}>
        {sign}
        {x.value}
      </span>{" "}
      <span className="muted small">{x.context}</span>
    </li>
  );
}

export default function NumberGuard({
  n,
  checked,
  onChange,
}: {
  n?: NumberChange | null;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  if (!needsNumbers(n)) return null;
  return (
    <div className="number-guard">
      <div>
        <strong>Numbers change:</strong> {n!.removed.length} removed, {n!.added.length} added. Check them against your
        results before taking this.
      </div>
      <ul>
        {n!.removed.map((x, i) => (
          <Seen key={`r${i}`} x={x} sign="−" />
        ))}
        {n!.added.map((x, i) => (
          <Seen key={`a${i}`} x={x} sign="+" />
        ))}
      </ul>
      <label>
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> numbers checked
      </label>
    </div>
  );
}

export function mergeNumbers(list: (NumberChange | undefined | null)[]): NumberChange {
  const out: NumberChange = { removed: [], added: [], changed: false };
  for (const n of list) {
    if (!n) continue;
    out.removed.push(...n.removed);
    out.added.push(...n.added);
  }
  out.changed = !!(out.removed.length || out.added.length);
  return out;
}
