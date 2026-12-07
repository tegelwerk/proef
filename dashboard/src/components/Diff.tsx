// A unified diff, coloured by line.

export default function Diff({ text }: { text: string }) {
  if (!text) return null;
  return (
    <pre className="diff">
      {text.split("\n").map((ln, i) => {
        const cls = ln.startsWith("+++") || ln.startsWith("---") ? "diff-file" : ln.startsWith("@@") ? "diff-hunk"
          : ln.startsWith("+") ? "diff-add" : ln.startsWith("-") ? "diff-del" : "";
        return (
          <span key={i} className={cls}>
            {ln}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}
