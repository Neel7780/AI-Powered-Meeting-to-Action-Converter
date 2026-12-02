import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import './chat-reply.css';

const statuses: Record<string, string> = {
  TODO: 'border-neutral-700 bg-neutral-800 text-neutral-300',
  IN_PROGRESS: 'border-indigo-500/25 bg-indigo-500/10 text-indigo-300',
  BLOCKED: 'border-rose-500/25 bg-rose-500/10 text-rose-300',
  DONE: 'border-emerald-500/25 bg-emerald-500/10 text-emerald-300',
};

const components: Components = {
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    : <span>{children}</span>,
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
  strong: ({ children }) => {
    const status = typeof children === 'string' ? children.toUpperCase() : '';
    const colors = Object.hasOwn(statuses, status) ? statuses[status] : undefined;
    return colors
      ? <span className={`inline-block rounded border px-1.5 align-middle text-xs font-medium ${colors}`}>{status.replaceAll('_', ' ')}</span>
      : <strong>{children}</strong>;
  },
  pre: ({ children }) => <pre tabIndex={0}>{children}</pre>,
  table: ({ children }) => (
    <div className="chat-reply-table" role="region" aria-label="Reply table" tabIndex={0}>
      <table>{children}</table>
    </div>
  ),
};

export default function ChatReply({ content, allowLinks }: { content: string; allowLinks: boolean }) {
  // Unwrap a reply presented as a Markdown document, while keeping code samples fenced.
  const document = content.match(/^\s*(`{3,}|~{3,})(?:markdown|md)[ \t]*\r?\n([\s\S]*?)\r?\n\1[ \t]*\s*$/i);

  return (
    <div className="chat-reply">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={components}
        skipHtml
        urlTransform={(url) => allowLinks && /^https?:\/\//i.test(url) ? url : undefined}
      >
        {document?.[2] ?? content}
      </Markdown>
    </div>
  );
}
