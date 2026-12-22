import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Camera, RefreshCw, AlertCircle, CheckCircle2, ArrowLeft } from 'lucide-react';
import FaceGuide from './FaceGuide';
import LivenessChallenge from './LivenessChallenge';
import { apiUrl, parseJsonResponse } from '../api';

export default function CameraCapture({
  sessionToken,
  eventName,
  challengeType,
  challengePrompt,
  livenessTimeout = 30,
  onLivenessComplete,
  onCapture,
  onRestartSession,
}) {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);

  const [cameraReady, setCameraReady] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [livenessState, setLivenessState] = useState('ready'); // ready | verifying | complete | failed
  const [statusError, setStatusError] = useState('');
  const [faceFeedback, setFaceFeedback] = useState('Align your face within the oval');
  const [faceDetected, setFaceDetected] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(livenessTimeout);

  useEffect(() => {
    setLivenessState('ready');
    setStatusError('');
    setSecondsLeft(livenessTimeout);
  }, [sessionToken, livenessTimeout]);

  useEffect(() => {
    let active = true;

    async function startCamera() {
      if (!navigator.mediaDevices?.getUserMedia) {
        setCameraError(
          'Camera API unavailable. On mobile devices, open this site over HTTPS (https://...) so the browser permits camera access.'
        );
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: {
            facingMode: 'user',
            width: { ideal: 1280 },
            height: { ideal: 720 },
          },
          audio: false,
        });
        if (!active) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
        }
        setCameraReady(true);
        setCameraError('');
      } catch (err) {
        setCameraError(
          err?.message || 'Camera access denied. Please allow camera permissions and retry.'
        );
      }
    }

    startCamera();
    return () => {
      active = false;
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop());
      }
    };
  }, []);

  useEffect(() => {
    if (livenessState === 'complete' || !sessionToken) return;
    const interval = setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          setLivenessState('failed');
          setStatusError('Session timed out (30s). Tap New Session to retry.');
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [sessionToken, livenessState]);

  useEffect(() => {
    if (!cameraReady || livenessState === 'complete') return;

    let cancelled = false;
    const detector =
      typeof window !== 'undefined' && 'FaceDetector' in window
        ? new window.FaceDetector({ fastMode: true, maxDetectedFaces: 1 })
        : null;

    const timer = setInterval(async () => {
      const video = videoRef.current;
      if (!video || video.readyState < 2 || cancelled) return;

      if (detector) {
        try {
          const faces = await detector.detect(video);
          if (faces.length > 0) {
            setFaceDetected(true);
            setFaceFeedback('Subject locked — perform prompt & tap below');
          } else {
            setFaceDetected(false);
            setFaceFeedback('Align your face within the oval');
          }
          return;
        } catch {
          // Fall through
        }
      }

      const canvas = canvasRef.current;
      if (!canvas) return;
      canvas.width = 64;
      canvas.height = 64;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(video, 0, 0, 64, 64);
      const pixels = ctx.getImageData(16, 12, 32, 40).data;
      let sum = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        sum += (pixels[i] + pixels[i + 1] + pixels[i + 2]) / 3;
      }
      const avg = sum / (pixels.length / 4);
      if (avg > 25) {
        setFaceDetected(true);
        setFaceFeedback('Subject ready — tap scan & follow prompt');
      } else {
        setFaceDetected(false);
        setFaceFeedback('Move into brighter light and center your face');
      }
    }, 700);

    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [cameraReady, livenessState]);

  const captureFrame = () => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || video.videoWidth === 0) return null;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(video, 0, 0);
    return canvas.toDataURL('image/jpeg', 0.9);
  };

  const handleVerifyLiveness = async () => {
    if (!sessionToken || !cameraReady || livenessState === 'verifying') return;
    setStatusError('');
    setLivenessState('verifying');

    try {
      const capturedFrames = [];
      for (let i = 0; i < 10; i++) {
        const frame = captureFrame();
        if (frame) capturedFrames.push(frame);
        await new Promise((r) => setTimeout(r, 200));
      }

      const response = await fetch(apiUrl('/api/scan/verify-liveness'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_token: sessionToken,
          video_frames: capturedFrames,
        }),
      });
      const result = await parseJsonResponse(response);

      if (result.liveness_passed) {
        setLivenessState('locking');
        onLivenessComplete?.();

        // Give the guest a brief moment to center straight after blink/turn/smile,
        // then capture a 5-frame front burst + 3 liveness poses for max first-scan recall.
        await new Promise((r) => setTimeout(r, 250));
        const frontFrames = [];
        for (let i = 0; i < 5; i++) {
          const f = captureFrame();
          if (f) frontFrames.push(f);
          await new Promise((r) => setTimeout(r, 140));
        }

        const spacedLiveness = [];
        if (capturedFrames.length >= 3) {
          spacedLiveness.push(
            capturedFrames[0],
            capturedFrames[Math.floor(capturedFrames.length / 2)],
            capturedFrames[capturedFrames.length - 1]
          );
        }
        const combinedFrames = [...frontFrames, ...spacedLiveness].slice(0, 8);
        setLivenessState('complete');
        if (combinedFrames.length > 0) {
          onCapture?.(combinedFrames[0], combinedFrames);
        }
      } else {
        setLivenessState('failed');
        setStatusError(
          result.reason || 'Liveness check did not pass. Perform the motion clearly and retry.'
        );
      }
    } catch (err) {
      setLivenessState('failed');
      setStatusError(err.message || 'Liveness check failed.');
    }
  };

  const guideStatus =
    livenessState === 'complete'
      ? 'verified'
      : livenessState === 'failed'
        ? 'error'
        : faceDetected
          ? 'detected'
          : 'positioning';

  return (
    <div className="fixed inset-0 z-30 flex h-[100dvh] w-screen flex-col justify-between overflow-hidden bg-[#09090B]">
      {cameraError ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center p-8 text-center">
          <AlertCircle className="mb-3 h-12 w-12 text-rose-400" />
          <p className="max-w-sm text-sm font-medium text-rose-200">{cameraError}</p>
        </div>
      ) : (
        <video
          ref={videoRef}
          autoPlay
          playsInline
          muted
          className="mirror absolute inset-0 h-full w-full object-cover"
        />
      )}

      {!cameraError && <FaceGuide status={guideStatus} feedbackText={faceFeedback} />}

      {/* Top HUD */}
      <div className="relative z-20 mx-auto w-full max-w-xl space-y-2.5 px-4 pt-3 sm:pt-5">
        <div className="flex items-center justify-between">
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-[#09090B]/75 px-3.5 py-1.5 text-xs font-semibold text-[#FAFAFA] backdrop-blur-md transition hover:border-[#F5C478]/40"
          >
            <ArrowLeft className="h-3.5 w-3.5 text-[#F5C478]" />
            Exit
          </Link>

          {eventName && (
            <span className="font-tech max-w-[160px] truncate rounded-full border border-[#F5C478]/35 bg-[#09090B]/80 px-3 py-1 text-[10px] uppercase tracking-wider text-[#F5C478] backdrop-blur-md">
              {eventName}
            </span>
          )}

          {livenessState === 'complete' ? (
            <span className="font-tech inline-flex items-center gap-1.5 rounded-full border border-emerald-400/40 bg-emerald-500/20 px-3 py-1 text-[11px] font-medium uppercase tracking-wider text-emerald-300 backdrop-blur-md">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Verified
            </span>
          ) : (
            <span className="font-tech inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-[#09090B]/75 px-3 py-1 text-[11px] uppercase tracking-wider text-[#FAFAFA] backdrop-blur-md">
              <span className="h-2 w-2 rounded-full bg-[#F5C478] animate-pulse" />
              {livenessState === 'verifying'
                ? 'Capturing 2s'
                : livenessState === 'locking'
                  ? 'Locking Portrait'
                  : 'Viewfinder Live'}
            </span>
          )}
        </div>

        <LivenessChallenge
          challengeType={challengeType}
          customPrompt={challengePrompt}
          livenessState={livenessState}
          secondsLeft={secondsLeft}
        />
      </div>

      {/* Bottom Shutter Bar */}
      <div className="relative z-20 mx-auto w-full max-w-xl space-y-3 px-4 pb-6 pt-3">
        {statusError && (
          <div className="flex items-start gap-2.5 rounded-2xl border border-rose-400/40 bg-[#09090B]/85 p-3.5 text-xs text-rose-200 backdrop-blur-md">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{statusError}</span>
          </div>
        )}

        <div className="flex flex-col gap-2.5 sm:flex-row">
          {livenessState !== 'complete' ? (
            <button
              type="button"
              disabled={
                !cameraReady ||
                livenessState === 'verifying' ||
                livenessState === 'locking' ||
                secondsLeft === 0
              }
              onClick={handleVerifyLiveness}
              className="button-primary flex flex-1 items-center justify-center gap-2 py-4 text-sm"
            >
              <Camera className="h-4 w-4" />
              {livenessState === 'verifying'
                ? 'Analyzing Liveness (2s)...'
                : livenessState === 'locking'
                  ? 'Hold Still — Locking Best Frames...'
                  : 'Verify & Find My Photos'}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                const img = captureFrame();
                if (img) onCapture?.(img);
              }}
              className="button-primary flex flex-1 items-center justify-center gap-2 py-4 text-sm"
            >
              <Camera className="h-4 w-4" />
              Capture Again
            </button>
          )}

          {(livenessState === 'failed' || secondsLeft === 0) && onRestartSession && (
            <button
              type="button"
              onClick={onRestartSession}
              className="button-ghost inline-flex items-center justify-center gap-2 bg-[#09090B]/85 px-6 py-4 text-sm font-semibold backdrop-blur-md"
            >
              <RefreshCw className="h-4 w-4 text-[#F5C478]" />
              New Session
            </button>
          )}
        </div>
      </div>

      <canvas ref={canvasRef} className="hidden" />
    </div>
  );
}
