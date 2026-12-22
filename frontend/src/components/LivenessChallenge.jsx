import React from 'react';
import { Eye, ArrowLeft, ArrowRight, Smile, ShieldCheck, Timer } from 'lucide-react';

const CHALLENGE_META = {
  blink: {
    icon: Eye,
    label: 'Blink naturally once or twice',
    hint: 'Keep your eyes inside the oval reticle',
  },
  'turn-left': {
    icon: ArrowLeft,
    label: 'Turn slightly to your left',
    hint: 'Slowly rotate your chin left, then back center',
  },
  'turn-right': {
    icon: ArrowRight,
    label: 'Turn slightly to your right',
    hint: 'Slowly rotate your chin right, then back center',
  },
  smile: {
    icon: Smile,
    label: 'Give a natural smile',
    hint: 'Look into the lens and smile briefly',
  },
};

export default function LivenessChallenge({
  challengeType = 'blink',
  customPrompt,
  livenessState = 'ready',
  secondsLeft = 30,
}) {
  const meta = CHALLENGE_META[challengeType] || CHALLENGE_META.blink;
  const Icon = livenessState === 'complete' ? ShieldCheck : meta.icon;

  return (
    <div className="rounded-2xl border border-white/15 bg-[#09090B]/75 px-4 py-3 shadow-2xl backdrop-blur-xl">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border ${
              livenessState === 'complete'
                ? 'border-emerald-400/40 bg-emerald-400/15 text-emerald-300'
                : 'border-[#F5C478]/40 bg-[#F5C478]/15 text-[#F5C478]'
            }`}
          >
            <Icon className="h-4 w-4" />
          </div>
          <div>
            <p className="text-sm font-semibold text-[#FAFAFA]">
              {livenessState === 'complete'
                ? 'Presence Verified'
                : customPrompt || meta.label}
            </p>
            <p className="text-[11px] text-[#A1A1AA]">
              {livenessState === 'complete'
                ? 'Searching biometric archive...'
                : meta.hint}
            </p>
          </div>
        </div>

        {livenessState !== 'complete' && (
          <div
            className={`font-tech flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
              secondsLeft <= 8
                ? 'border-rose-400/40 bg-rose-500/20 text-rose-300'
                : 'border-white/10 bg-white/[0.05] text-[#FAFAFA]'
            }`}
          >
            <Timer className="h-3 w-3 text-[#F5C478]" />
            <span>{secondsLeft}s</span>
          </div>
        )}
      </div>
    </div>
  );
}
