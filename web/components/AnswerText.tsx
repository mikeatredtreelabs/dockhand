// An agent's answer, as written: line breaks kept, and **bold** shown in bold. The text is
// rendered as plain React text, never as HTML, so nothing in it can run in the browser.
export function AnswerText({ text }: { text: string }) {
  return (
    <div className="space-y-1 text-sm leading-6 text-slate-800">
      {text.split("\n").map((line, i) => (
        <p key={i} className="min-h-[0.5rem] whitespace-pre-wrap">
          {line.split(/(\*\*[^*]+\*\*)/g).map((part, j) =>
            part.startsWith("**") && part.endsWith("**") ? (
              <strong key={j}>{part.slice(2, -2)}</strong>
            ) : (
              <span key={j}>{part}</span>
            ),
          )}
        </p>
      ))}
    </div>
  );
}
