import React, { useState } from 'react';
import {
  Archive,
  Download,
  ExternalLink,
  FolderOpen,
  Loader2,
  SearchX,
  Sparkles,
  RefreshCw,
  Maximize2,
  X,
  MapPin,
} from 'lucide-react';
import { apiUrl } from '../api';

export default function ResultsGrid({
  matches = [],
  totalSearched = 0,
  processingTimeMs = 0,
  onScanAgain,
  showDriveLocation = false,
}) {
  const [lightboxMatch, setLightboxMatch] = useState(null);
  const [zipQuality, setZipQuality] = useState('hd'); // 'hd' (fast ~500KB/pic) | 'original' (full camera file)
  const [zipping, setZipping] = useState(false);
  const [zipError, setZipError] = useState('');

  const handleDownloadAllZip = async () => {
    if (!matches.length || zipping) return;
    setZipping(true);
    setZipError('');

    try {
      const items = [];
      for (const match of matches) {
        if (!match.download_url) continue;
        const qIndex = match.download_url.indexOf('?');
        const params = new URLSearchParams(qIndex >= 0 ? match.download_url.slice(qIndex + 1) : '');
        const exp = Number(params.get('exp'));
        const sig = params.get('sig');
        if (match.embedding_id && Number.isFinite(exp) && sig) {
          items.push({ embedding_id: match.embedding_id, exp, sig });
        }
      }

      if (!items.length) {
        throw new Error('No downloadable photos available.');
      }

      const zipName = `facematch-${matches.length}-${zipQuality === 'hd' ? 'hd' : 'originals'}.zip`;
      const resp = await fetch(apiUrl('/api/media/download-zip'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          items,
          filename: zipName,
          quality: zipQuality,
        }),
      });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || 'Could not create ZIP archive.');
      }

      const blob = await resp.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = zipName;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 5000);
    } catch (err) {
      setZipError(err.message || 'Failed to download ZIP archive.');
    } finally {
      setZipping(false);
    }
  };

  const getPreviewSrc = (match) => {
    if (match.preview_url) return apiUrl(match.preview_url);
    if (match.thumbnail) return `data:image/jpeg;base64,${match.thumbnail}`;
    return null;
  };

  const getDownloadHref = (match) => {
    if (match.download_url) return apiUrl(match.download_url);
    return getPreviewSrc(match) || '#';
  };

  if (!matches.length) {
    return (
      <div className="studio-card mx-auto max-w-xl rounded-3xl p-12 text-center">
        <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-full border border-white/10 bg-white/[0.04] text-[#71717A]">
          <SearchX className="h-7 w-7" />
        </div>
        <span className="font-tech text-[10px] uppercase tracking-[0.2em] text-[#71717A]">
          0 Matches Found
        </span>
        <h3 className="font-editorial mt-2 text-3xl text-[#FAFAFA]">No frames matched yet</h3>
        <p className="mt-2.5 text-sm text-[#A1A1AA]">
          Searched {totalSearched.toLocaleString()} indexed face{totalSearched === 1 ? '' : 's'} in{' '}
          {Math.round(processingTimeMs)}ms with no matches above the similarity cutoff.
        </p>
        {onScanAgain && (
          <button
            type="button"
            onClick={onScanAgain}
            className="button-primary mt-7 inline-flex items-center gap-2 text-xs"
          >
            <RefreshCw className="h-4 w-4" />
            Try Another Scan
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Editorial Summary Header */}
      <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl px-6 py-4">
        <div className="flex items-center gap-3.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#F5C478]/35 bg-[#F5C478]/15 text-[#F5C478]">
            <Sparkles className="h-4 w-4" />
          </div>
          <div>
            <h2 className="font-editorial text-2xl leading-none text-[#FAFAFA]">
              {matches.length} Recovered Frame{matches.length === 1 ? '' : 's'}
            </h2>
            <p className="font-tech mt-1 text-[11px] uppercase tracking-[0.14em] text-[#A1A1AA]">
              {totalSearched.toLocaleString()} vectors searched &bull; {Math.round(processingTimeMs)}ms
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div
            className="inline-flex rounded-full border border-white/10 bg-[#09090B] p-0.5 text-[11px]"
            title="HD (Fast) downloads crisp 2048px photos ~40x faster; Original downloads full 20MB+ camera files"
          >
            <button
              type="button"
              onClick={() => setZipQuality('hd')}
              disabled={zipping}
              className={`rounded-full px-3 py-1.5 font-semibold transition ${
                zipQuality === 'hd'
                  ? 'bg-[#F5C478]/20 text-[#F5C478]'
                  : 'text-[#A1A1AA] hover:text-white'
              }`}
            >
              HD (Fast)
            </button>
            <button
              type="button"
              onClick={() => setZipQuality('original')}
              disabled={zipping}
              className={`rounded-full px-3 py-1.5 font-semibold transition ${
                zipQuality === 'original'
                  ? 'bg-[#F5C478]/20 text-[#F5C478]'
                  : 'text-[#A1A1AA] hover:text-white'
              }`}
            >
              Original
            </button>
          </div>

          <button
            type="button"
            onClick={handleDownloadAllZip}
            disabled={zipping}
            className="button-primary inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold disabled:opacity-60"
          >
            {zipping ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Preparing ZIP...
              </>
            ) : (
              <>
                <Archive className="h-3.5 w-3.5" />
                Download All (.zip)
              </>
            )}
          </button>

          {onScanAgain && (
            <button
              type="button"
              onClick={onScanAgain}
              className="button-ghost inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold"
            >
              <RefreshCw className="h-3.5 w-3.5 text-[#F5C478]" />
              Scan Again
            </button>
          )}
        </div>
      </div>

      {zipError && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
          {zipError}
        </div>
      )}

      {/* Contact Sheet Gallery Grid */}
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {matches.map((match) => {
          const isExternalUrl =
            match.image_url?.startsWith('http://') || match.image_url?.startsWith('https://');
          const imgSrc = getPreviewSrc(match);

          return (
            <div
              key={match.embedding_id}
              className="studio-card group flex flex-col overflow-hidden rounded-2xl transition duration-300 hover:border-[#F5C478]/40"
            >
              <div className="relative aspect-[4/3] w-full overflow-hidden bg-[#09090B]">
                {imgSrc ? (
                  <img
                    src={imgSrc}
                    alt={match.image_filename || 'Matched photo'}
                    loading="lazy"
                    decoding="async"
                    referrerPolicy="no-referrer"
                    onError={(e) => {
                      const el = e.currentTarget;
                      if (
                        !el.dataset.retriedProxy &&
                        !el.src.startsWith('data:') &&
                        !el.src.includes('proxy=1')
                      ) {
                        el.dataset.retriedProxy = '1';
                        const sep = el.src.includes('?') ? '&' : '?';
                        el.src = `${el.src}${sep}proxy=1`;
                        return;
                      }
                      if (match.thumbnail && !el.src.startsWith('data:')) {
                        el.src = `data:image/jpeg;base64,${match.thumbnail}`;
                      }
                    }}
                    className="h-full w-full object-cover transition duration-500 group-hover:scale-[1.04]"
                  />
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-[#71717A]">
                    No Preview
                  </div>
                )}

                <span className="font-tech absolute left-3 top-3 rounded-full border border-emerald-400/35 bg-[#09090B]/80 px-2.5 py-1 text-[11px] font-medium text-emerald-300 backdrop-blur-md">
                  {match.confidence}% Match
                </span>

                {imgSrc && (
                  <button
                    type="button"
                    onClick={() => setLightboxMatch(match)}
                    className="absolute bottom-3 right-3 rounded-full border border-white/15 bg-[#09090B]/80 p-2 text-[#FAFAFA] backdrop-blur-md transition hover:border-[#F5C478]/50 hover:text-[#F5C478]"
                    title="Inspect full photo"
                  >
                    <Maximize2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              <div className="flex flex-1 flex-col justify-between gap-3.5 p-4">
                <div className="min-w-0 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <p className="truncate text-sm font-semibold text-[#FAFAFA]">
                      {match.label || match.image_filename}
                    </p>
                    <span className="font-tech shrink-0 text-[10px] uppercase tracking-wider text-[#71717A]">
                      {match.source_type?.replace('_', ' ') || 'Drive'}
                    </span>
                  </div>

                  {showDriveLocation && (
                    <div className="rounded-xl border border-white/[0.07] bg-[#09090B]/80 p-2.5 text-xs">
                      <div className="flex items-start gap-1.5 text-[#F5C478]">
                        <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span className="font-tech break-all text-[11px] leading-snug">
                          {match.drive_location
                            ? match.drive_location
                            : `${match.source_type?.replace('_', ' ')} / ${match.image_filename}`}
                        </span>
                      </div>

                      {(isExternalUrl || match.drive_folder_url) && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          {match.drive_folder_url && (
                            <a
                              href={match.drive_folder_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] font-medium text-[#FAFAFA] transition hover:border-[#F5C478]/40"
                            >
                              <FolderOpen className="h-3 w-3 text-[#F5C478]" />
                              Drive Folder
                            </a>
                          )}
                          {isExternalUrl && (
                            <a
                              href={match.image_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] font-medium text-[#FAFAFA] transition hover:border-[#F5C478]/40"
                            >
                              <ExternalLink className="h-3 w-3 text-[#F5C478]" />
                              Open File
                            </a>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <a
                    href={getDownloadHref(match)}
                    download={match.image_filename || `facematch-${match.embedding_id}.jpg`}
                    className="button-primary flex flex-1 items-center justify-center gap-1.5 py-2.5 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Download Original
                  </a>

                  {!showDriveLocation && isExternalUrl && (
                    <a
                      href={match.image_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="button-ghost inline-flex shrink-0 items-center justify-center p-2.5 text-xs"
                      title="Open in Google Drive"
                    >
                      <ExternalLink className="h-3.5 w-3.5 text-[#F5C478]" />
                    </a>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Darkroom Lightbox Modal */}
      {lightboxMatch && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/92 p-4 backdrop-blur-lg"
          onClick={() => setLightboxMatch(null)}
        >
          <div
            className="studio-card relative max-h-[92vh] w-full max-w-4xl overflow-hidden rounded-3xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] px-5 py-3.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-[#FAFAFA]">
                  {lightboxMatch.label || lightboxMatch.image_filename}
                </p>
                {showDriveLocation && lightboxMatch.drive_location && (
                  <p className="font-tech truncate text-[11px] text-[#F5C478]">
                    {lightboxMatch.drive_location}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-2">
                <a
                  href={getDownloadHref(lightboxMatch)}
                  download={
                    lightboxMatch.image_filename || `facematch-${lightboxMatch.embedding_id}.jpg`
                  }
                  className="button-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs"
                >
                  <Download className="h-3.5 w-3.5" />
                  Download
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxMatch(null)}
                  className="rounded-full border border-white/10 bg-white/[0.05] p-2 text-[#A1A1AA] transition hover:text-white"
                  aria-label="Close preview"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            <div className="flex max-h-[78vh] items-center justify-center bg-black p-3">
              <img
                src={getPreviewSrc(lightboxMatch)}
                alt={lightboxMatch.image_filename}
                decoding="async"
                referrerPolicy="no-referrer"
                onError={(e) => {
                  const el = e.currentTarget;
                  if (
                    !el.dataset.retriedProxy &&
                    !el.src.startsWith('data:') &&
                    !el.src.includes('proxy=1')
                  ) {
                    el.dataset.retriedProxy = '1';
                    const sep = el.src.includes('?') ? '&' : '?';
                    el.src = `${el.src}${sep}proxy=1`;
                    return;
                  }
                  if (lightboxMatch.thumbnail && !el.src.startsWith('data:')) {
                    el.src = `data:image/jpeg;base64,${lightboxMatch.thumbnail}`;
                  }
                }}
                className="max-h-[74vh] w-auto rounded-lg object-contain"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
