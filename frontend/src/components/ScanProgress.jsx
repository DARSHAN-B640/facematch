import React from 'react';
import { Loader2, Aperture } from 'lucide-react';

export default function ScanProgress({
  stage = 'scanning',
  message = 'Analyzing biometric signature...',
  progress = null,
  queueInfo = null,
}) {
  const totalImages = progress?.total_images || 0;
  const processedImages = progress?.processed_images || 0;
  const pct = totalImages > 0 ? Math.min(100, Math.round((processedImages / totalImages) * 100)) : 0;

  return (
    <div className="studio-card mx-auto flex max-w-lg flex-col items-center justify-center rounded-3xl p-10 text-center">
      <div className="relative mb-6 flex h-20 w-20 items-center justify-center rounded-full border border-[#F5C478]/30 bg-[#F5C478]/10 text-[#F5C478]">
        <Aperture className="h-8 w-8" />
        <Loader2 className="absolute -inset-1 h-[88px] w-[88px] animate-spin text-[#F5C478]/60" strokeWidth={1.5} />
      </div>

      <span className="font-tech text-[10px] uppercase tracking-[0.2em] text-[#F5C478]">
        {stage === 'verifying'
          ? 'Step 01 / Liveness'
          : stage === 'queued'
            ? 'Live FIFO Queue'
            : stage === 'indexing'
              ? 'Archive Sync'
              : 'Step 02 / Vector Search'}
      </span>

      <h3 className="font-editorial mt-2 text-3xl text-[#FAFAFA]">
        {stage === 'verifying'
          ? 'Preparing camera session'
          : stage === 'queued'
            ? queueInfo?.position > 0
              ? `Position #${queueInfo.position} in queue`
              : 'Your turn next'
            : stage === 'indexing'
              ? 'Scanning Drive albums'
              : 'Matching across archive'}
      </h3>
      <p className="mt-2 max-w-sm text-sm leading-relaxed text-[#A1A1AA]">{message}</p>

      {progress && (
        <div className="mt-7 w-full space-y-2">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-gradient-to-r from-[#F5C478] to-[#34D399] transition-all duration-500"
              style={{ width: `${Math.max(pct, 6)}%` }}
            />
          </div>
          <div className="font-tech flex justify-between text-[11px] text-[#A1A1AA]">
            <span>
              {processedImages.toLocaleString()} / {totalImages.toLocaleString()} photos
            </span>
            <span>{progress.total_faces?.toLocaleString() || 0} faces</span>
          </div>
        </div>
      )}
    </div>
  );
}
