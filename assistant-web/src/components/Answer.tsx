import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

interface Props {
  text: string;
  sourceNumbers: number[];
  onCite: (n: number) => void;
}

/** Markdown from the model. Raw HTML in it is never rendered. */
export function Answer({ text, sourceNumbers, onCite }: Props) {
  // Turns [1] and [1, 2] into links, but only for sources that exist.
  const tidy = text.replace(/\s*((?:\[\d+(?:,\s*\d+)*\]\s?)+)([.,;])/g, (_, marks: string, stop: string) => {
    return `${stop} ${marks.trim()}`; // "back [1]." reads better as "back. [1]"
  });
  const linked = tidy.replace(/\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g, (whole, list: string) => {
    const numbers = list.split(',').map(Number);
    return numbers.every((n) => sourceNumbers.includes(n))
      ? numbers.map((n) => `[${n}](#source-${n})`).join('')
      : whole;
  });
  return (
    <div className="answer">
      <Markdown
        remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
        components={{
          a({ href, children }) {
            const source = href?.match(/^#source-(\d+)$/)?.[1];
            if (!source) {
              return (
                <a href={href} target="_blank" rel="noreferrer">
                  {children}
                </a>
              );
            }
            return (
              <button
                type="button"
                className="cite"
                aria-label={`Source ${source}`}
                onClick={() => onCite(Number(source))}
              >
                {source}
              </button>
            );
          },
          table: ({ children }) => (
            <div className="table-scroll">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {linked}
      </Markdown>
    </div>
  );
}
