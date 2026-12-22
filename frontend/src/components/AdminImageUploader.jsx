import React, { useRef, useState } from 'react';
import { Upload, Image as ImageIcon, CheckCircle2, AlertCircle, X } from 'lucide-react';
import { apiUrl, parseJsonResponse } from '../api';

export default function AdminImageUploader({ adminToken, eventId, onSuccess }) {
  const inputRef = useRef(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState('');
  const [label, setLabel] = useState('');
  const [uploading, setUploading] = useState(false);
  const [message, setMessage] = useState(null);

  const handleFileSelect = (file) => {
    if (!file) return;
    setSelectedFile(file);
    setMessage(null);
    const reader = new FileReader();
    reader.onload = () => setPreviewUrl(reader.result);
    reader.readAsDataURL(file);
  };

  const clearSelection = () => {
    setSelectedFile(null);
    setPreviewUrl('');
    if (inputRef.current) inputRef.current.value = '';
  };

  const handleUpload = async (e) => {
    e.preventDefault();
    if (!selectedFile) return;

    setUploading(true);
    setMessage(null);

    try {
      const formData = new FormData();
      formData.append('file', selectedFile);
      if (label.trim()) formData.append('label', label.trim());
      if (eventId) formData.append('event_id', eventId);

      const resp = await fetch(apiUrl('/api/admin/index-image'), {
        method: 'POST',
        headers: { Authorization: `Bearer ${adminToken}` },
        body: formData,
      });
      const data = await parseJsonResponse(resp);
      setMessage({
        type: 'success',
        text: `Indexed ${data.faces_found} face${data.faces_found === 1 ? '' : 's'} from ${selectedFile.name}.`,
      });
      clearSelection();
      setLabel('');
      onSuccess?.();
    } catch (err) {
      setMessage({ type: 'error', text: err.message || 'Upload failed' });
    } finally {
      setUploading(false);
    }
  };

  return (
    <form onSubmit={handleUpload} className="studio-card space-y-4 rounded-2xl p-6">
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#F5C478]/30 bg-[#F5C478]/10 text-[#F5C478]">
          <Upload className="h-4 w-4" />
        </div>
        <div>
          <h3 className="text-sm font-bold text-[#FAFAFA]">Static Portrait Upload</h3>
          <p className="text-xs text-[#A1A1AA]">JPG, PNG, or WebP &bull; Auto face-cropped</p>
        </div>
      </div>

      {!selectedFile ? (
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            handleFileSelect(e.dataTransfer.files?.[0]);
          }}
          onClick={() => inputRef.current?.click()}
          className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-white/15 bg-[#09090B]/70 p-8 text-center transition hover:border-[#F5C478]/50"
        >
          <ImageIcon className="mb-2.5 h-8 w-8 text-[#71717A]" />
          <p className="text-sm font-medium text-[#FAFAFA]">
            Drop a photo here or <span className="text-[#F5C478]">browse files</span>
          </p>
          <p className="mt-1 text-xs text-[#71717A]">
            Generates 128-d neural vectors immediately
          </p>
        </div>
      ) : (
        <div className="relative overflow-hidden rounded-2xl border border-white/10 bg-[#09090B]">
          <img src={previewUrl} alt="Preview" className="max-h-56 w-full object-contain" />
          <button
            type="button"
            onClick={clearSelection}
            className="absolute right-2.5 top-2.5 rounded-full bg-[#09090B]/85 p-1.5 text-[#A1A1AA] hover:text-white"
            aria-label="Remove selected image"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <input
        ref={inputRef}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        className="hidden"
        onChange={(e) => handleFileSelect(e.target.files?.[0])}
      />

      <div>
        <label className="font-tech mb-1.5 block text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
          Subject / Event Label (optional)
        </label>
        <input
          type="text"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="e.g., Keynote Speaker"
          className="w-full rounded-xl border border-white/10 bg-[#09090B] px-3.5 py-2.5 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
        />
      </div>

      {message && (
        <div
          className={`flex items-center gap-2 rounded-xl border p-3 text-xs ${
            message.type === 'success'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
          }`}
        >
          {message.type === 'success' ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{message.text}</span>
        </div>
      )}

      <button
        type="submit"
        disabled={!selectedFile || uploading}
        className="button-primary w-full py-3 text-xs"
      >
        {uploading ? 'Indexing Faces...' : 'Index Uploaded Image'}
      </button>
    </form>
  );
}
