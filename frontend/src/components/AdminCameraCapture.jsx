import React, { useEffect, useRef, useState } from 'react';
import { Camera, ShieldCheck, AlertCircle, CheckCircle2, Video, VideoOff } from 'lucide-react';
import { apiUrl, parseJsonResponse } from '../api';

export default function AdminCameraCapture({ adminToken, eventId, onSuccess }) {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);

  const [cameraActive, setCameraActive] = useState(false);
  const [checkLiveness, setCheckLiveness] = useState(false);
  const [label, setLabel] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [statusMessage, setStatusMessage] = useState(null);

  const stopCamera = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setCameraActive(false);
  };

  useEffect(() => stopCamera, []);

  const startCamera = async () => {
    setStatusMessage(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setStatusMessage({
        type: 'error',
        text: 'Camera API unavailable. Open this site over HTTPS (https://...) on mobile.',
      });
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user', width: { ideal: 960 } },
        audio: false,
      });
      streamRef.current = stream;
      if (videoRef.current) {
        videoRef.current.srcObject = stream;
      }
      setCameraActive(true);
    } catch (err) {
      setStatusMessage({
        type: 'error',
        text: err?.message || 'Unable to access webcam.',
      });
    }
  };

  const captureFrame = () => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || video.videoWidth === 0) return null;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    return canvas.toDataURL('image/jpeg', 0.9);
  };

  const handleCaptureSelfie = async () => {
    if (!cameraActive || submitting) return;
    setSubmitting(true);
    setStatusMessage(null);

    try {
      let videoFrames = undefined;
      if (checkLiveness) {
        videoFrames = [];
        for (let i = 0; i < 8; i++) {
          const frame = captureFrame();
          if (frame) videoFrames.push(frame);
          await new Promise((r) => setTimeout(r, 200));
        }
      }

      const selfieImage = captureFrame();
      if (!selfieImage) throw new Error('Camera frame not ready yet.');

      const resp = await fetch(apiUrl('/api/admin/index-selfie'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({
          selfie_image: selfieImage,
          check_liveness: checkLiveness,
          video_frames: videoFrames,
          label: label.trim() || undefined,
          event_id: eventId || undefined,
        }),
      });

      const data = await parseJsonResponse(resp);
      setStatusMessage({
        type: 'success',
        text: `Stored ${data.embeddings_stored} embedding${data.embeddings_stored === 1 ? '' : 's'}${
          data.liveness_verified ? ' (Liveness verified)' : ''
        }.`,
      });
      setLabel('');
      onSuccess?.();
    } catch (err) {
      setStatusMessage({ type: 'error', text: err.message || 'Selfie capture failed' });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="studio-card space-y-4 rounded-2xl p-6">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#F5C478]/30 bg-[#F5C478]/10 text-[#F5C478]">
            <Camera className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-[#FAFAFA]">Live Studio Capture</h3>
            <p className="text-xs text-[#A1A1AA]">Capture &amp; enroll via live lens</p>
          </div>
        </div>

        <button
          type="button"
          onClick={cameraActive ? stopCamera : startCamera}
          className="button-ghost inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium"
        >
          {cameraActive ? (
            <VideoOff className="h-3.5 w-3.5 text-rose-400" />
          ) : (
            <Video className="h-3.5 w-3.5 text-[#F5C478]" />
          )}
          {cameraActive ? 'Stop Lens' : 'Start Lens'}
        </button>
      </div>

      <div className="relative aspect-[3/4] sm:aspect-[4/3] min-h-[340px] w-full overflow-hidden rounded-2xl border border-white/10 bg-[#09090B]">
        {cameraActive ? (
          <>
            <video ref={videoRef} autoPlay playsInline muted className="mirror h-full w-full object-cover" />
            {checkLiveness && (
              <div className="absolute bottom-3 left-3 right-3 rounded-xl border border-[#F5C478]/30 bg-[#09090B]/80 px-3 py-1.5 text-center text-xs text-[#F5C478] backdrop-blur-md">
                Blink naturally during capture when verification is active
              </div>
            )}
          </>
        ) : (
          <div className="flex h-full flex-col items-center justify-center p-6 text-center">
            <Camera className="mb-2.5 h-8 w-8 text-[#71717A]" />
            <p className="text-xs text-[#A1A1AA]">Click &ldquo;Start Lens&rdquo; to open live preview</p>
          </div>
        )}
      </div>

      <canvas ref={canvasRef} className="hidden" />

      <div>
        <label className="font-tech mb-1.5 block text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
          Label (optional)
        </label>
        <input
          type="text"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="e.g., VIP Guest"
          className="w-full rounded-xl border border-white/10 bg-[#09090B] px-3.5 py-2.5 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
        />
      </div>

      <label className="flex cursor-pointer items-center gap-2.5 rounded-xl border border-white/10 bg-[#09090B]/70 p-3">
        <input
          type="checkbox"
          checked={checkLiveness}
          onChange={(e) => setCheckLiveness(e.target.checked)}
          className="h-4 w-4 rounded border-white/20 bg-[#18181D] text-[#F5C478] focus:ring-[#F5C478]"
        />
        <ShieldCheck className="h-4 w-4 shrink-0 text-[#34D399]" />
        <span className="text-xs font-medium text-[#FAFAFA]">
          Verify my face (run blink liveness audit before storing)
        </span>
      </label>

      {statusMessage && (
        <div
          className={`flex items-center gap-2 rounded-xl border p-3 text-xs ${
            statusMessage.type === 'success'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
          }`}
        >
          {statusMessage.type === 'success' ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{statusMessage.text}</span>
        </div>
      )}

      <button
        type="button"
        disabled={!cameraActive || submitting}
        onClick={handleCaptureSelfie}
        className="button-primary w-full py-3 text-xs"
      >
        {submitting
          ? checkLiveness
            ? 'Verifying Blink & Indexing...'
            : 'Capturing & Indexing...'
          : 'Capture & Enroll Selfie'}
      </button>
    </div>
  );
}
