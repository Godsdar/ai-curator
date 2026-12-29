import type { ReactNode } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

const CITE = "#cite-";
// Every second part is code: names[1] in an example is not a link to a source.
const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;

interface Props {
  children: string;
  /** Turns [1] into a button that shows the source. It stands right after the word, like a footnote. */
  cite?: (marker: number) => ReactNode;
}

/** Text written by a teacher or the curator. HTML in it is shown as text, dangerous links are removed. */
export function Text({ children, cite }: Props) {
  const source = cite
    ? children.split(CODE).map((part, i) => (i % 2 ? part : part.replace(/[ \t]*\[(\d+)\]/g, `[$1](${CITE}$1)`))).join("")
    : children;
  return (
    <div className="prose">
      <Markdown remarkPlugins={[remarkGfm]} components={{
        // The page already has its h1, so headings inside the text start one level lower.
        h1: ({ children }) => <h2>{children}</h2>,
        h2: ({ children }) => <h2>{children}</h2>,
        // A wide table or code scrolls on its own, and the keyboard can reach it.
        pre: ({ children }) => <pre tabIndex={0}>{children}</pre>,
        table: ({ children }) => <div className="scroll" tabIndex={0}><table>{children}</table></div>,
        a: ({ children, href }) =>
          cite && href?.startsWith(CITE) ? cite(Number(href.slice(CITE.length))) : <a href={href}>{children}</a>,
      }}>{source}</Markdown>
    </div>
  );
}
