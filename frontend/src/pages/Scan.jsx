import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Aperture, AlertCircle, RefreshCw } from 'lucide-react';
import CameraCapture from '../components/CameraCapture';
import ResultsGrid from '../components/ResultsGrid';
import ScanProgress from '../components/ScanProgress';
import { apiUrl, parseJsonResponse } from '../api';

export default function Scan() {
  const [searchParams] = useSearchParams();
  const eventId = searchParams.get('event');
  const shareKey = searchParams.get('k') || '';
  const [eventInfo, setEventInfo] = useState(null);
  const [session, setSession] = useState(null);
  const [phase, setPhase] = useState('initializing'); // initializing | invite_required | camera | matching | queued | indexing | results | error
  const [error, setError] = useState('');
  const [scanResult, setScanResult] = useState(null);
  const [indexingProgress, setIndexingProgress] = useState(null);
  const [queueInfo, setQueueInfo] = useState(null);
  const initiatedRef = useRef(false);

  const startSession = useCallback(async () => {
    if (!eventId || !shareKey) {
      setPhase('invite_required');
      return;
    }
    setPhase('initializing');
    setError('');
    setScanResult(null);

    try {
      const params = new URLSearchParams({ event_id: eventId, k: shareKey });
      const resp = await fetch(apiUrl(`/api/scan/initiate?${params.toString()}`), {
        method: 'POST',
      });
      const data = await parseJsonResponse(resp);
      sessionStorage.setItem('scanToken', data.session_token);
      setSession(data);
      setPhase('camera');
    } catch (err) {
      setError(err.message || 'Could not initialize scan session.');
      setPhase('error');
    }
  }, [eventId, shareKey]);

  useEffect(() => {
    if (!eventId || !shareKey) {
      setEventInfo(null);
      return;
    }
    fetch(
      apiUrl(
        `/api/scan/event/${encodeURIComponent(eventId)}?k=${encodeURIComponent(shareKey)}`
      )
    )
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => setEventInfo(data))
      .catch(() => {});
  }, [eventId, shareKey]);

  useEffect(() => {
    if (initiatedRef.current) return;
    initiatedRef.current = true;
    startSession();
  }, [startSession]);

  const handleSelfieCapture = async (selfieBase64, selfieFrames = []) => {
    const token = session?.session_token || sessionStorage.getItem('scanToken');
    if (!token) return;

    setPhase('matching');
    setError('');

    try {
      const resp = await fetch(apiUrl('/api/scan/submit'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_token: token,
          selfie_image: selfieBase64,
          selfie_frames: Array.isArray(selfieFrames) ? selfieFrames : [],
        }),
      });
      const data = await parseJsonResponse(resp);
      setScanResult(data);
      if (data.status === 'queued' || data.status === 'indexing') {
        if (data.status === 'queued') {
          setQueueInfo({
            position: data.queue_position ?? 1,
            length: data.queue_length ?? 1,
          });
          setIndexingProgress(null);
          setPhase('queued');
        } else {
          setQueueInfo(null);
          setIndexingProgress(data.progress || null);
          setPhase(data.total_faces_searched > 0 ? 'results' : 'indexing');
        }
        while (true) {
          await new Promise((r) => setTimeout(r, data.status === 'queued' ? 1000 : 2000));
          const pollResp = await fetch(apiUrl(`/api/scan/result/${token}`));
          const pollData = await parseJsonResponse(pollResp);
          setScanResult(pollData);
          if (pollData.status === 'complete') {
            setQueueInfo(null);
            setIndexingProgress(null);
            setPhase('results');
            break;
          }
          if (pollData.status === 'queued') {
            setQueueInfo({
              position: pollData.queue_position ?? 0,
              length: pollData.queue_length ?? 0,
            });
            setPhase('queued');
          } else {
            setQueueInfo(null);
            setIndexingProgress(pollData.progress || null);
            setPhase(pollData.total_faces_searched > 0 ? 'results' : 'indexing');
          }
        }
      } else {
        setQueueInfo(null);
        setIndexingProgress(null);
        setPhase('results');
      }
    } catch (err) {
      setError(err.message || 'Failed to match selfie.');
      setPhase('error');
    }
  };

  if (phase === 'camera' && session) {
    return (
      <CameraCapture
        sessionToken={session.session_token}
        eventName={eventInfo?.name}
        challengeType={session.challenge_type}
        challengePrompt={session.challenge_prompt}
        livenessTimeout={session.liveness_timeout}
        onCapture={handleSelfieCapture}
        onRestartSession={startSession}
      />
    );
  }

  return (
    <div className="studio-ambient min-h-screen bg-[#09090B] text-[#FAFAFA]">
      <header className="sticky top-0 z-20 border-b border-white/[0.07] bg-[#09090B]/80 backdrop-blur-xl">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <Link
            to="/"
            className="inline-flex items-center gap-2 text-xs font-semibold text-[#A1A1AA] transition hover:text-white"
          >
            <ArrowLeft className="h-4 w-4 text-[#F5C478]" />
            Home
          </Link>

          <div className="flex items-center gap-2">
            <Aperture className="h-4 w-4 text-[#F5C478]" />
            <span className="font-tech text-xs uppercase tracking-[0.16em] text-[#FAFAFA]">
              Biometric Match
            </span>
          </div>

          <div className="w-16" />
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 py-10">
        {phase === 'initializing' && (
          <ScanProgress stage="verifying" message="Setting up encrypted liveness challenge..." />
        )}

        {phase === 'matching' && (
          <ScanProgress
            stage="matching"
            message="Extracting 128-d neural signature and scanning every indexed album..."
          />
        )}

        {phase === 'queued' && (
          <ScanProgress
            stage="queued"
            message={
              queueInfo?.position > 0
                ? `High event traffic — you are #${queueInfo.position} in the FIFO queue. Your scan starts automatically.`
                : 'Processing your face scan right now...'
            }
            queueInfo={queueInfo}
          />
        )}

        {phase === 'indexing' && (
          <ScanProgress
            stage="indexing"
            message="Scanning all Google Drive folders and subfolders. Matches appear automatically."
            progress={indexingProgress}
          />
        )}

        {phase === 'results' && scanResult && (
          <div className="space-y-5">
            {indexingProgress && (
              <div className="rounded-2xl border border-[#F5C478]/30 bg-[#F5C478]/10 px-5 py-3.5 text-xs text-[#F8D493]">
                <div className="flex flex-wrap items-center justify-between gap-2 font-medium">
                  <span>
                    Scanning remaining Drive photos in background (
                    {indexingProgress.processed_images?.toLocaleString() || 0} /{' '}
                    {indexingProgress.total_images?.toLocaleString() || 0})...
                  </span>
                  <span className="font-tech">
                    {indexingProgress.total_faces?.toLocaleString() || 0} faces indexed
                  </span>
                </div>
              </div>
            )}
            <ResultsGrid
              matches={scanResult.matches}
              totalSearched={scanResult.total_faces_searched}
              processingTimeMs={scanResult.processing_time_ms}
              onScanAgain={startSession}
            />
          </div>
        )}

        {phase === 'invite_required' && (
          <div className="studio-card mx-auto max-w-lg rounded-3xl border-[#F5C478]/30 p-8 text-center">
            <Aperture className="mx-auto mb-3 h-10 w-10 text-[#F5C478]" />
            <h2 className="font-editorial text-2xl text-[#FAFAFA]">Event QR Link Required</h2>
            <p className="mt-2 text-sm leading-relaxed text-[#A1A1AA]">
              To protect guest privacy, each scan is locked to a specific event. Please scan the
              official event QR code or open the invite link shared by the organizer.
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-3">
              <Link to="/" className="button-ghost px-5 py-2.5 text-xs font-semibold">
                Back Home
              </Link>
              <Link to="/admin" className="button-primary px-5 py-2.5 text-xs">
                Open Studio Console
              </Link>
            </div>
          </div>
        )}

        {phase === 'error' && (
          <div className="studio-card mx-auto max-w-lg rounded-3xl border-rose-500/30 p-8 text-center">
            <AlertCircle className="mx-auto mb-3 h-10 w-10 text-rose-400" />
            <h2 className="font-editorial text-2xl text-[#FAFAFA]">Scan Interrupted</h2>
            <p className="mt-2 text-sm text-rose-200/80">{error}</p>
            <button
              type="button"
              onClick={startSession}
              className="button-primary mt-6 inline-flex items-center gap-2 text-xs"
            >
              <RefreshCw className="h-4 w-4" />
              Start Fresh Scan
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
