import React, { useState } from 'react';
import { Calendar, Plus, User, Sparkles, X, AlertCircle } from 'lucide-react';
import { apiUrl, parseJsonResponse } from '../api';

export default function CreateEventModal({ adminToken, isOpen, onClose, onCreated }) {
  const [name, setName] = useState('');
  const [eventDate, setEventDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [creatorName, setCreatorName] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  if (!isOpen) return null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!name.trim() || !eventDate.trim() || !creatorName.trim()) {
      setError('Please answer all 3 questions to create the event.');
      return;
    }

    setSubmitting(true);
    setError('');
    try {
      const resp = await fetch(apiUrl('/api/admin/events'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({
          name: name.trim(),
          event_date: eventDate.trim(),
          creator_name: creatorName.trim(),
        }),
      });
      const data = await parseJsonResponse(resp);
      setName('');
      setCreatorName('');
      onCreated?.(data.event);
    } catch (err) {
      setError(err.message || 'Could not create event.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/85 p-4 backdrop-blur-lg"
      onClick={onClose}
    >
      <div
        className="studio-card relative w-full max-w-lg rounded-3xl p-7 sm:p-8"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Window Title Bar */}
        <div className="mb-6 flex items-center justify-between border-b border-white/[0.08] pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full border border-[#F5C478]/40 bg-[#F5C478]/15 text-[#F5C478]">
              <Plus className="h-5 w-5" />
            </div>
            <div>
              <h2 className="font-editorial text-3xl leading-none text-[#FAFAFA]">+ Event</h2>
              <p className="mt-1 text-xs text-[#A1A1AA]">
                Answer these 3 questions to set up a new event workspace
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-full border border-white/10 bg-white/[0.04] p-2 text-[#A1A1AA] transition hover:text-white"
            aria-label="Close + Event window"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-5">
          {/* Question 1 */}
          <div>
            <label className="font-tech mb-2 flex items-center gap-2 text-[10px] uppercase tracking-[0.18em] text-[#F5C478]">
              <span>01 / Event Name</span>
            </label>
            <div className="relative">
              <Sparkles className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-[#71717A]" />
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g., XYZ Wedding"
                className="w-full rounded-2xl border border-white/10 bg-[#09090B] py-3 pl-11 pr-4 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
              />
            </div>
          </div>

          {/* Question 2 */}
          <div>
            <label className="font-tech mb-2 flex items-center gap-2 text-[10px] uppercase tracking-[0.18em] text-[#F5C478]">
              <span>02 / Event Date</span>
            </label>
            <div className="relative">
              <Calendar className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-[#71717A]" />
              <input
                type="date"
                required
                value={eventDate}
                onChange={(e) => setEventDate(e.target.value)}
                className="w-full rounded-2xl border border-white/10 bg-[#09090B] py-3 pl-11 pr-4 text-sm text-[#FAFAFA] focus:border-[#F5C478]/60 focus:outline-none [color-scheme:dark]"
              />
            </div>
          </div>

          {/* Question 3 */}
          <div>
            <label className="font-tech mb-2 flex items-center gap-2 text-[10px] uppercase tracking-[0.18em] text-[#F5C478]">
              <span>03 / Event Creator Name</span>
            </label>
            <div className="relative">
              <User className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-[#71717A]" />
              <input
                type="text"
                required
                value={creatorName}
                onChange={(e) => setCreatorName(e.target.value)}
                placeholder="e.g., Darshan"
                className="w-full rounded-2xl border border-white/10 bg-[#09090B] py-3 pl-11 pr-4 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
              />
            </div>
          </div>

          {error && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="button-ghost px-5 py-3 text-xs font-semibold"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="button-primary inline-flex items-center gap-2 px-7 py-3 text-xs"
            >
              <Plus className="h-4 w-4" />
              {submitting ? 'Creating Event...' : 'Create Event'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

