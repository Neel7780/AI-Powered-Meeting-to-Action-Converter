import { useEffect, useState } from 'react';
import { ExternalLink, Globe } from 'lucide-react';

import type { LinkPreviewData } from '../../types/workspaceChat';
import { fetchLinkPreview, sanitizeAttachmentUrl } from '../../services/chatService';
import { extractSafeHostname } from '../../utils/chatHelpers';

interface LinkPreviewCardProps {
  url: string;
}

export default function LinkPreviewCard({ url }: LinkPreviewCardProps) {
  const [preview, setPreview] = useState<LinkPreviewData | null>(null);

  useEffect(() => {
    let cancelled = false;

    fetchLinkPreview(url).then((data) => {
      if (!cancelled && data && (data.title || data.description || data.image)) {
        setPreview(data);
      }
    });

    return () => {
      cancelled = true;
    };
  }, [url]);

  if (!preview) return null;

  const safeHref = /^https?:\/\//i.test(preview.url) ? preview.url : url;
  const safeImage = sanitizeAttachmentUrl(preview.image);

  return (
    <a
      href={safeHref}
      target="_blank"
      rel="noopener noreferrer"
      className="mt-2 flex max-w-md overflow-hidden rounded-lg border border-white/10 bg-[#0b0b0e] transition-colors hover:border-white/25 hover:bg-[#111116]"
    >
      <div className="min-w-0 flex-1 p-3">
        <div className="flex items-center gap-1.5 font-mono text-[10px] text-neutral-400">
          <Globe className="size-3 shrink-0 text-neutral-400" />
          <span className="truncate">{preview.site_name || extractSafeHostname(safeHref)}</span>
          <ExternalLink className="size-3 shrink-0 opacity-60" />
        </div>

        {preview.title && (
          <p className="mt-1 line-clamp-1 text-xs font-semibold text-white">
            {preview.title}
          </p>
        )}

        {preview.description && (
          <p className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed text-neutral-400">
            {preview.description}
          </p>
        )}
      </div>

      {safeImage && (
        <div className="w-24 shrink-0 border-l border-white/10 bg-[#070709]">
          <img
            src={safeImage}
            alt={preview.title || 'Link preview'}
            loading="lazy"
            className="h-full w-full object-cover"
          />
        </div>
      )}
    </a>
  );
}
