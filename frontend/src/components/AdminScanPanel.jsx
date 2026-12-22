import React, { useEffect, useRef, useState } from 'react';
import { Camera, Video, VideoOff, Upload, ScanFace, AlertCircle, ShieldCheck } from 'lucide-react';
import ResultsGrid from './ResultsGrid';
import ScanProgress from './ScanProgress';
import { apiUrl, parseJsonResponse } from '../api';

export default function AdminScanPanel({ adminToken, eventId }) {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const fileInputRef = useRef(null);
  const streamRef = useRef(null);

  const [cameraActive, setCameraActive] = useState(false);
  const [checkLiveness, setCheckLiveness] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [indexingProgress, setIndexingProgress] = useState(null);
  const [error, setError] = useState('');
  const [scanResult, setScanResult] = useState(null);

  const stopCamera = () => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setCameraActive(false);
  };

  useEffect(() => stopCamera, []);

  const startCamera = async () => {
    setError('');
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Camera API unavailable. Open this page over HTTPS (https://...) on mobile.');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
      streamRef.current = stream;
      if (videoRef.current) videoRef.current.srcObject = stream;
      setCameraActive(true);
    } catch (err) {
      setError(err?.message || 'Unable to access webcam.');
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

  const runAdminScan = async (selfieBase64, videoFrames) => {
    setScanning(true);
    setError('');
    try {
      const resp = await fetch(apiUrl('/api/admin/scan'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({
          selfie_image: selfieBase64,
          check_liveness: checkLiveness && Boolean(videoFrames?.length),
          video_frames: videoFrames,
          event_id: eventId || undefined,
        }),
      });
      const data = await parseJsonResponse(resp);
      setScanResult(data);
      if (data.status === 'indexing' && data.session_token) {
        setIndexingProgress(data.progress || null);
        while (true) {
          await new Promise((r) => setTimeout(r, 2000));
          const pollResp = await fetch(apiUrl(`/api/scan/result/${data.session_token}`));
          const pollData = await parseJsonResponse(pollResp);
          setScanResult(pollData);
          if (pollData.status === 'complete') {
            setIndexingProgress(null);
            break;
          }
          setIndexingProgress(pollData.progress || null);
        }
      } else {
        setIndexingProgress(null);
      }
    } catch (err) {
      setError(err.message || 'Admin face scan failed.');
    } finally {
      setScanning(false);
    }
  };

  const handleCameraScan = async () => {
    if (!cameraActive || scanning) return;
    let videoFrames = undefined;
    if (checkLiveness) {
      videoFrames = [];
      for (let i = 0; i < 8; i++) {
        const frame = captureFrame();
        if (frame) videoFrames.push(frame);
        await new Promise((r) => setTimeout(r, 200));
      }
    }
    const selfie = captureFrame();
    if (!selfie) {
      setError('Camera frame not ready.');
      return;
    }
    await runAdminScan(selfie, videoFrames);
  };

  const handleFileUploadScan = (file) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        runAdminScan(reader.result);
      }
    };
    reader.readAsDataURL(file);
  };

  return (
    <div className="space-y-6">
      <div className="studio-card space-y-5 rounded-2xl p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#F5C478]/30 bg-[#F5C478]/10 text-[#F5C478]">
              <ScanFace className="h-5 w-5" />
            </div>
            <div>
              <h2 className="font-editorial text-2xl leading-none text-[#FAFAFA]">
                Admin Scan &amp; Drive Locator
              </h2>
              <p className="mt-1 text-xs text-[#A1A1AA]">
                Locate every photo of a subject, download originals, and inspect exact Drive folder
                paths.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={cameraActive ? stopCamera : startCamera}
              className="button-ghost inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold"
            >
              {cameraActive ? (
                <VideoOff className="h-3.5 w-3.5 text-rose-400" />
              ) : (
                <Video className="h-3.5 w-3.5 text-[#F5C478]" />
              )}
              {cameraActive ? 'Stop Lens' : 'Open Camera'}
            </button>

            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={scanning}
              className="button-ghost inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold"
            >
              <Upload className="h-3.5 w-3.5 text-[#F5C478]" />
              Search by Photo
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              className="hidden"
              onChange={(e) => handleFileUploadScan(e.target.files?.[0])}
            />
          </div>
        </div>

        <div className="relative mx-auto aspect-[3/4] sm:aspect-[4/3] min-h-[340px] w-full max-w-xl overflow-hidden rounded-2xl border border-white/10 bg-[#09090B]">
          {cameraActive ? (
            <>
              <video ref={videoRef} autoPlay playsInline muted className="mirror h-full w-full object-cover" />
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <div className="w-[72%] max-w-[300px] aspect-[3/4] rounded-[50%] border-2 border-dashed border-[#F5C478]/80" />
              </div>
            </>
          ) : (
            <div className="flex h-full flex-col items-center justify-center p-6 text-center">
              <Camera className="mb-2.5 h-10 w-10 text-[#71717A]" />
              <p className="text-sm text-[#A1A1AA]">
                Click &ldquo;Open Camera&rdquo; for a live scan or &ldquo;Search by Photo&rdquo; to
                upload a reference portrait
              </p>
            </div>
          )}
        </div>

        <canvas ref={canvasRef} className="hidden" />

        <label className="mx-auto flex max-w-xl cursor-pointer items-center gap-2.5 rounded-xl border border-white/10 bg-[#09090B]/70 p-3">
          <input
            type="checkbox"
            checked={checkLiveness}
            onChange={(e) => setCheckLiveness(e.target.checked)}
            className="h-4 w-4 rounded border-white/20 bg-[#18181D] text-[#F5C478] focus:ring-[#F5C478]"
          />
          <ShieldCheck className="h-4 w-4 shrink-0 text-[#34D399]" />
          <span className="text-xs font-medium text-[#FAFAFA]">
            Require blink liveness check when scanning with camera
          </span>
        </label>

        {error && (
          <div className="mx-auto flex max-w-xl items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {cameraActive && (
          <div className="mx-auto max-w-xl">
            <button
              type="button"
              disabled={scanning}
              onClick={handleCameraScan}
              className="button-primary w-full py-3.5 text-xs"
            >
              {scanning ? 'Scanning Archive...' : 'Scan Face & Locate in Drive'}
            </button>
          </div>
        )}
      </div>

      {indexingProgress && (!scanResult || scanResult.total_faces_searched === 0) && (
        <ScanProgress
          stage="indexing"
          message="Scanning every Google Drive folder, subfolder, and image before returning matches..."
          progress={indexingProgress}
        />
      )}

      {indexingProgress && scanResult && scanResult.total_faces_searched > 0 && (
        <div className="rounded-2xl border border-[#F5C478]/30 bg-[#F5C478]/10 px-5 py-3 text-xs text-[#F8D493]">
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

      {scanResult && (
        <ResultsGrid
          matches={scanResult.matches}
          totalSearched={scanResult.total_faces_searched}
          processingTimeMs={scanResult.processing_time_ms}
          showDriveLocation={true}
          onScanAgain={() => setScanResult(null)}
        />
      )}
    </div>
  );
}
