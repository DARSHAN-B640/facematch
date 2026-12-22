import React from 'react';

export default function FaceGuide({
  status = 'positioning',
  feedbackText = 'Align your face within the frame',
}) {
  const ringStyle =
    status === 'verified'
      ? 'border-emerald-400 shadow-[0_0_32px_rgba(52,211,153,0.45),0_0_0_9999px_rgba(9,9,11,0.58)]'
      : status === 'error'
        ? 'border-rose-400 shadow-[0_0_32px_rgba(251,113,133,0.45),0_0_0_9999px_rgba(9,9,11,0.58)]'
        : status === 'detected'
          ? 'border-[#F5C478] shadow-[0_0_32px_rgba(245,196,120,0.45),0_0_0_9999px_rgba(9,9,11,0.50)]'
          : 'border-[#F5C478]/75 border-dashed shadow-[0_0_24px_rgba(245,196,120,0.28),0_0_0_9999px_rgba(9,9,11,0.58)]';

  return (
    <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center overflow-hidden">
      {/* Precision Viewfinder Frame + Oval Reticle */}
      <div className="relative flex items-center justify-center">
        <div
          className={`w-[76vw] max-w-[340px] aspect-[3/4] max-h-[54dvh] rounded-[50%] border-[3px] transition-all duration-300 ${ringStyle}`}
        />
        {/* Subtle studio corner marks */}
        <span className="absolute -left-3 -top-3 h-4 w-4 border-l-2 border-t-2 border-white/35 rounded-tl-sm" />
        <span className="absolute -right-3 -top-3 h-4 w-4 border-r-2 border-t-2 border-white/35 rounded-tr-sm" />
        <span className="absolute -bottom-3 -left-3 h-4 w-4 border-b-2 border-l-2 border-white/35 rounded-bl-sm" />
        <span className="absolute -bottom-3 -right-3 h-4 w-4 border-b-2 border-r-2 border-white/35 rounded-br-sm" />
      </div>

      <div className="relative z-10 mt-5 rounded-full border border-white/15 bg-[#09090B]/80 px-4 py-1.5 text-xs font-medium text-[#FAFAFA] backdrop-blur-md">
        {feedbackText}
      </div>
    </div>
  );
}
