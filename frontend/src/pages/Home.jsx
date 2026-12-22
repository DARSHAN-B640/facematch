import React from 'react';
import { Link } from 'react-router-dom';
import { Aperture, ArrowUpRight, Lock, ScanFace, ShieldCheck, FolderGit2 } from 'lucide-react';

export default function Home() {
  return (
    <div className="studio-ambient flex min-h-screen flex-col bg-[#09090B] text-[#FAFAFA]">
      {/* Minimal Studio Top Bar */}
      <header className="sticky top-0 z-20 border-b border-white/[0.07] bg-[#09090B]/80 backdrop-blur-xl">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <Link to="/" className="group flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-full border border-[#F5C478]/40 bg-[#F5C478]/10 text-[#F5C478] transition group-hover:bg-[#F5C478]/20">
              <Aperture className="h-4 w-4" />
            </div>
            <div className="flex flex-col leading-none">
              <span className="text-base font-bold tracking-tight">FaceMatch</span>
              <span className="font-tech mt-0.5 text-[9px] uppercase tracking-[0.22em] text-[#71717A]">
                Biometric Archive
              </span>
            </div>
          </Link>

          <nav className="flex items-center gap-2.5">
            <Link
              to="/scan"
              className="rounded-full px-4 py-2 text-xs font-semibold text-[#A1A1AA] transition hover:text-white"
            >
              Live Scan
            </Link>
            <Link
              to="/admin"
              className="button-ghost inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold"
            >
              <Lock className="h-3.5 w-3.5 text-[#F5C478]" />
              Studio Console
            </Link>
          </nav>
        </div>
      </header>

      {/* Editorial Hero */}
      <main className="flex flex-1 flex-col justify-center">
        <section className="mx-auto w-full max-w-6xl px-6 py-16 sm:py-24">
          <div className="mx-auto max-w-4xl text-center">
            <div className="mb-7 inline-flex items-center gap-2.5 rounded-full border border-white/10 bg-white/[0.03] px-4 py-1.5">
              <span className="h-1.5 w-1.5 rounded-full bg-[#F5C478] shadow-[0_0_8px_#F5C478]" />
              <span className="font-tech text-[11px] uppercase tracking-[0.18em] text-[#A1A1AA]">
                Neural Face Retrieval &bull; Zero Login Required
              </span>
            </div>

            <h1 className="font-editorial text-5xl font-normal leading-[0.98] text-[#FAFAFA] sm:text-7xl md:text-[5.25rem]">
              Every frame you&apos;re in,{' '}
              <span className="italic text-[#F5C478]">recovered in seconds.</span>
            </h1>

            <p className="mx-auto mt-7 max-w-2xl text-base leading-relaxed text-[#A1A1AA] sm:text-lg">
              Verify your presence with a brief live camera check and unlock every high-resolution
              photograph of yourself across nested event galleries—private, instant, and ready to
              download.
            </p>

            <div className="mt-10 flex flex-col items-center justify-center gap-3.5 sm:flex-row">
              <Link
                to="/scan"
                className="button-primary inline-flex w-full items-center justify-center gap-2.5 px-8 py-4 text-sm sm:w-auto"
              >
                <ScanFace className="h-4 w-4" />
                Begin Face Scan
                <ArrowUpRight className="h-4 w-4" />
              </Link>
              <Link
                to="/admin"
                className="button-ghost inline-flex w-full items-center justify-center gap-2 px-7 py-4 text-sm font-semibold sm:w-auto"
              >
                Open Studio Console
              </Link>
            </div>
          </div>

          {/* Architectural 3-Pillar Bento Strip */}
          <div className="mt-20 grid grid-cols-1 gap-4 md:grid-cols-3">
            <div className="studio-card group rounded-2xl p-6 transition hover:border-[#F5C478]/30">
              <div className="mb-5 flex items-center justify-between">
                <span className="font-tech text-[11px] uppercase tracking-[0.18em] text-[#F5C478]">
                  01 / Archive Crawl
                </span>
                <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.03] text-[#FAFAFA]">
                  <FolderGit2 className="h-4 w-4" />
                </div>
              </div>
              <h2 className="font-editorial text-2xl text-[#FAFAFA]">
                Deep Drive Indexing
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-[#A1A1AA]">
                Recursively traverses public Google Drive folders and nested sub-albums, indexing
                thousands of photographs into compact neural embeddings.
              </p>
            </div>

            <div className="studio-card group rounded-2xl p-6 transition hover:border-[#F5C478]/30">
              <div className="mb-5 flex items-center justify-between">
                <span className="font-tech text-[11px] uppercase tracking-[0.18em] text-[#34D399]">
                  02 / Anti-Spoof
                </span>
                <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.03] text-[#34D399]">
                  <ShieldCheck className="h-4 w-4" />
                </div>
              </div>
              <h2 className="font-editorial text-2xl text-[#FAFAFA]">
                Live Presence Gate
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-[#A1A1AA]">
                Randomized blink, head-turn, and smile prompts paired with frame-motion texture
                analysis block static photo replays and unauthorized lookups.
              </p>
            </div>

            <div className="studio-card group rounded-2xl p-6 transition hover:border-[#F5C478]/30">
              <div className="mb-5 flex items-center justify-between">
                <span className="font-tech text-[11px] uppercase tracking-[0.18em] text-[#F5C478]">
                  03 / Original Files
                </span>
                <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/10 bg-white/[0.03] text-[#F5C478]">
                  <ScanFace className="h-4 w-4" />
                </div>
              </div>
              <h2 className="font-editorial text-2xl text-[#FAFAFA]">
                Direct Full Downloads
              </h2>
              <p className="mt-2 text-sm leading-relaxed text-[#A1A1AA]">
                Surfaces only photographs matching your biometric signature, complete with lightbox
                inspection and one-tap original resolution downloads.
              </p>
            </div>
          </div>
        </section>
      </main>

      {/* Studio Footer */}
      <footer className="border-t border-white/[0.07] py-6">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-3 px-6 text-xs text-[#71717A] sm:flex-row">
          <p className="font-tech uppercase tracking-[0.14em]">
            FaceMatch &mdash; Private Biometric Discovery
          </p>
          <Link
            to="/admin"
            className="font-semibold text-[#F5C478] transition hover:text-[#F8D493]"
          >
            Administrator Access &rarr;
          </Link>
        </div>
      </footer>
    </div>
  );
}
