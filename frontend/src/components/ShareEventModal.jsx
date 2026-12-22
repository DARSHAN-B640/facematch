import React, { useEffect, useMemo, useState } from 'react';
import QRCode from 'qrcode';
import { Check, Copy, Download, QrCode, Share2, Wifi, X } from 'lucide-react';
import { apiUrl } from '../api';

export default function ShareEventModal({ event, isOpen, onClose }) {
  const [lanIps, setLanIps] = useState([]);
  const [selectedOrigin, setSelectedOrigin] = useState('');
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [copied, setCopied] = useState(false);

  const isLocalhost =
    typeof window !== 'undefined' &&
    (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1');

  useEffect(() => {
    if (!isOpen) return;
    const currentOrigin = window.location.origin;
    setSelectedOrigin(currentOrigin);

    if (isLocalhost) {
      fetch(apiUrl('/api/health'))
        .then((r) => r.json())
        .then((data) => {
          const ips = data?.lan_ips || [];
          setLanIps(ips);
          if (ips.length > 0) {
            const portPart = window.location.port ? `:${window.location.port}` : '';
            setSelectedOrigin(`${window.location.protocol}//${ips[0]}${portPart}`);
          }
        })
        .catch(() => {});
    }
  }, [isOpen, isLocalhost]);

  const shareUrl = useMemo(() => {
    if (!event?.id || !selectedOrigin) return '';
    const params = new URLSearchParams({ event: event.id });
    if (event.share_token) params.set('k', event.share_token);
    return `${selectedOrigin}/scan?${params.toString()}`;
  }, [event?.id, event?.share_token, selectedOrigin]);

  useEffect(() => {
    if (!isOpen || !shareUrl) return;
    QRCode.toDataURL(shareUrl, {
      width: 480,
      margin: 2,
      color: {
        dark: '#09090B',
        light: '#FAFAFA',
      },
    })
      .then(setQrDataUrl)
      .catch((err) => console.error('QR generation error:', err));
  }, [isOpen, shareUrl]);

  if (!isOpen || !event) return null;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      window.prompt('Copy Event Scan Link:', shareUrl);
    }
  };

  const handleNativeShare = async () => {
    if (!navigator.share) {
      handleCopy();
      return;
    }
    try {
      await navigator.share({
        title: `${event.name} — Find Your Photos`,
        text: `Scan your face to recover all your photos from ${event.name}:`,
        url: shareUrl,
      });
    } catch {
      // User dismissed share sheet
    }
  };

  const safeSlug = (event.name || 'event')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');

  const originOptions =
    typeof window !== 'undefined'
      ? [
          ...lanIps.map((ip) => {
            const portPart = window.location.port ? `:${window.location.port}` : '';
            return {
              label: `Wi-Fi / Mobile (${ip})`,
              value: `${window.location.protocol}//${ip}${portPart}`,
            };
          }),
          { label: `Current (${window.location.host})`, value: window.location.origin },
        ]
      : [];

  // Deduplicate by value
  const uniqueOrigins = originOptions.filter(
    (opt, idx, arr) => arr.findIndex((o) => o.value === opt.value) === idx
  );

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/85 p-4 backdrop-blur-lg"
      onClick={onClose}
    >
      <div
        className="studio-card relative w-full max-w-md rounded-3xl p-6 sm:p-7"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-5 flex items-center justify-between border-b border-white/[0.08] pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full border border-[#F5C478]/40 bg-[#F5C478]/15 text-[#F5C478]">
              <QrCode className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <span className="font-tech text-[10px] uppercase tracking-[0.18em] text-[#F5C478]">
                Direct Guest Face Scan
              </span>
              <h2 className="font-editorial truncate text-2xl leading-none text-[#FAFAFA]">
                {event.name}
              </h2>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-full border border-white/10 bg-white/[0.04] p-2 text-[#A1A1AA] transition hover:text-white"
            aria-label="Close QR modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* QR Preview Card */}
        <div className="flex flex-col items-center rounded-2xl border border-white/10 bg-[#09090B] p-5 text-center">
          {qrDataUrl ? (
            <div className="overflow-hidden rounded-2xl bg-[#FAFAFA] p-3 shadow-2xl">
              <img src={qrDataUrl} alt={`QR code for ${event.name}`} className="h-52 w-52" />
            </div>
          ) : (
            <div className="flex h-52 w-52 items-center justify-center text-xs text-[#71717A]">
              Generating QR...
            </div>
          )}
          <p className="mt-3 text-xs text-[#A1A1AA]">
            Guests scan this QR or open the link to land directly on the face scanner for{' '}
            <strong className="text-[#FAFAFA]">{event.name}</strong>.
          </p>
        </div>

        {/* Network Host Selector (shown if multiple local origins detected) */}
        {uniqueOrigins.length > 1 && (
          <div className="mt-4">
            <label className="font-tech mb-1.5 flex items-center gap-1.5 text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              <Wifi className="h-3 w-3 text-[#F5C478]" />
              Share Host Address
            </label>
            <select
              value={selectedOrigin}
              onChange={(e) => setSelectedOrigin(e.target.value)}
              className="w-full rounded-xl border border-white/10 bg-[#09090B] px-3.5 py-2 text-xs text-[#FAFAFA] focus:border-[#F5C478]/60 focus:outline-none"
            >
              {uniqueOrigins.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Shareable URL Box */}
        <div className="mt-4 flex items-center gap-2 rounded-xl border border-white/10 bg-[#09090B] p-2 pl-3.5">
          <input
            type="text"
            readOnly
            value={shareUrl}
            onFocus={(e) => e.target.select()}
            className="font-tech w-full bg-transparent text-[11px] text-[#FAFAFA] focus:outline-none"
          />
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-white/10 px-3 py-1.5 text-xs font-semibold text-[#FAFAFA] transition hover:bg-white/20"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-emerald-300" /> : <Copy className="h-3.5 w-3.5 text-[#F5C478]" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>

        {/* Actions */}
        <div className="mt-5 flex items-center gap-2.5">
          {qrDataUrl && (
            <a
              href={qrDataUrl}
              download={`${safeSlug || 'facematch'}-qr.png`}
              className="button-primary flex flex-1 items-center justify-center gap-2 py-3 text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              Download QR PNG
            </a>
          )}
          <button
            type="button"
            onClick={handleNativeShare}
            className="button-ghost inline-flex items-center justify-center gap-2 px-5 py-3 text-xs font-semibold"
          >
            <Share2 className="h-3.5 w-3.5 text-[#F5C478]" />
            Share
          </button>
        </div>
      </div>
    </div>
  );
}

