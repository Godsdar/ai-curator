import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** Text written by a teacher. HTML in it is shown as text, dangerous links are removed. */
export function Text({ children }: { children: string }) {
  return (
    <div className="prose">
      <Markdown remarkPlugins={[remarkGfm]} components={{
        // The page already has its h1, so headings inside the text start one level lower.
        h1: ({ children }) => <h2>{children}</h2>,
        h2: ({ children }) => <h2>{children}</h2>,
        // A wide table or code scrolls on its own, and the keyboard can reach it.
        pre: ({ children }) => <pre tabIndex={0}>{children}</pre>,
        table: ({ children }) => <div className="scroll" tabIndex={0}><table>{children}</table></div>,
      }}>{children}</Markdown>
    </div>
  );
}
