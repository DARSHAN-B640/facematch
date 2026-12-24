import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  Calendar,
  Check,
  Clock,
  Download,
  ExternalLink,
  FolderOpen,
  FolderPlus,
  Images,
  ImageOff,
  MapPin,
  Pencil,
  QrCode,
  RefreshCw,
  ScanFace,
  Trash2,
  UploadCloud,
  User,
  UserCheck,
  Users,
  X,
} from 'lucide-react';
import AdminImageUploader from './AdminImageUploader';
import AdminCameraCapture from './AdminCameraCapture';
import AdminScanPanel from './AdminScanPanel';
import ShareEventModal from './ShareEventModal';
import { apiUrl, parseJsonResponse } from '../api';

const SOURCE_LABELS = {
  google_drive: 'Google Drive',
  manual_upload: 'Manual Upload',
  manual_selfie: 'Live Selfie',
};

const STATUS_BADGE = {
  pending: 'border-[#F5C478]/35 bg-[#F5C478]/15 text-[#F8D493]',
  indexing: 'border-sky-400/35 bg-sky-500/15 text-sky-300',
  complete: 'border-emerald-400/35 bg-emerald-500/15 text-emerald-300',
  error: 'border-rose-400/35 bg-rose-500/15 text-rose-300',
};

export default function EventWorkspace({ adminToken, event, onBack, onUnauthorized, onEventChanged }) {
  const [activeTab, setActiveTab] = useState('drive'); // drive | manual | faces | noface | scan
  const [driveUrl, setDriveUrl] = useState('');
  const [submittingDrive, setSubmittingDrive] = useState(false);
  const [driveMessage, setDriveMessage] = useState(null);

  const [folders, setFolders] = useState([]);
  const [stats, setStats] = useState({
    total_folders: 0,
    total_images: 0,
    total_faces: 0,
    total_no_face: 0,
    processing_queue: 0,
  });
  const [faces, setFaces] = useState([]);
  const [noFacePhotos, setNoFacePhotos] = useState([]);
  const [noFaceTotal, setNoFaceTotal] = useState(0);
  const [editingFaceId, setEditingFaceId] = useState(null);
  const [editLabel, setEditLabel] = useState('');
  const [deletingFaceId, setDeletingFaceId] = useState(null);
  const [deletingNoFaceId, setDeletingNoFaceId] = useState(null);
  const [filteringNoFace, setFilteringNoFace] = useState(false);
  const [filterNoFaceNotice, setFilterNoFaceNotice] = useState(null);
  const [showShareModal, setShowShareModal] = useState(false);

  const fetchEventData = useCallback(async () => {
    if (!adminToken || !event?.id) return;
    try {
      const qs = `?event_id=${encodeURIComponent(event.id)}`;
      const [foldersRes, facesRes, noFaceRes] = await Promise.all([
        fetch(apiUrl(`/api/admin/folders${qs}`), {
          headers: { Authorization: `Bearer ${adminToken}` },
        }),
        fetch(apiUrl(`/api/admin/faces${qs}`), {
          headers: { Authorization: `Bearer ${adminToken}` },
        }),
        fetch(apiUrl(`/api/admin/no-face-photos${qs}`), {
          headers: { Authorization: `Bearer ${adminToken}` },
        }),
      ]);

      if (foldersRes.status === 401 || facesRes.status === 401 || noFaceRes.status === 401) {
        onUnauthorized?.();
        return;
      }

      const foldersData = await parseJsonResponse(foldersRes);
      const facesData = await parseJsonResponse(facesRes);
      const noFaceData = await parseJsonResponse(noFaceRes);

      setFolders(foldersData.folders || []);
      setStats(
        foldersData.stats || {
          total_folders: 0,
          total_images: 0,
          total_faces: 0,
          total_no_face: 0,
          processing_queue: 0,
        }
      );
      setFaces(facesData.faces || []);
      setNoFacePhotos(noFaceData.photos || []);
      setNoFaceTotal(noFaceData.total ?? (noFaceData.photos || []).length);
    } catch (err) {
      console.error('Failed loading event workspace data:', err);
    }
  }, [adminToken, event?.id, onUnauthorized]);

  useEffect(() => {
    fetchEventData();
  }, [fetchEventData]);

  useEffect(() => {
    if (!adminToken || stats.processing_queue === 0) return;
    const id = setInterval(() => {
      fetchEventData();
      onEventChanged?.();
    }, 3000);
    return () => clearInterval(id);
  }, [adminToken, stats.processing_queue, fetchEventData, onEventChanged]);

  const handleIndexFolder = async (e) => {
    e.preventDefault();
    if (!driveUrl.trim()) return;
    setSubmittingDrive(true);
    setDriveMessage(null);

    try {
      const resp = await fetch(apiUrl('/api/admin/index-folder'), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({ drive_url: driveUrl.trim(), event_id: event.id }),
      });
      const data = await parseJsonResponse(resp);
      setDriveMessage({
        type: 'success',
        text: `Album queued for recursive scan (Job ${data.job_id.slice(0, 8)}...).`,
      });
      setDriveUrl('');
      fetchEventData();
      onEventChanged?.();
    } catch (err) {
      setDriveMessage({ type: 'error', text: err.message || 'Failed to queue folder' });
    } finally {
      setSubmittingDrive(false);
    }
  };

  const handleDeleteFolder = async (folderId) => {
    try {
      const resp = await fetch(apiUrl(`/api/admin/folders/${folderId}`), {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${adminToken}` },
      });
      await parseJsonResponse(resp);
      fetchEventData();
      onEventChanged?.();
    } catch (err) {
      console.error(err);
    }
  };

  const handleReindexFolder = async (folderId, mode = 'sync_new') => {
    try {
      const resp = await fetch(
        apiUrl(`/api/admin/folders/${folderId}/reindex?mode=${encodeURIComponent(mode)}`),
        {
          method: 'POST',
          headers: { Authorization: `Bearer ${adminToken}` },
        }
      );
      await parseJsonResponse(resp);
      fetchEventData();
      onEventChanged?.();
    } catch (err) {
      console.error(err);
    }
  };

  const handleAutoSyncChange = async (folderId, minutes) => {
    try {
      const resp = await fetch(apiUrl(`/api/admin/folders/${folderId}/auto-sync`), {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({ auto_sync_minutes: Number(minutes) }),
      });
      await parseJsonResponse(resp);
      fetchEventData();
    } catch (err) {
      console.error(err);
    }
  };

  const handleSaveFaceEdit = async (faceId) => {
    try {
      const resp = await fetch(apiUrl(`/api/admin/faces/${faceId}`), {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({ label: editLabel }),
      });
      await parseJsonResponse(resp);
      setEditingFaceId(null);
      fetchEventData();
    } catch (err) {
      console.error(err);
    }
  };

  const handleDeleteFace = async (faceId) => {
    if (deletingFaceId === faceId) return;
    setDeletingFaceId(faceId);
    try {
      const resp = await fetch(apiUrl(`/api/admin/faces/${faceId}`), {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${adminToken}` },
      });
      await parseJsonResponse(resp);
      setFaces((prev) => prev.filter((f) => f.id !== faceId));
      fetchEventData();
      onEventChanged?.();
    } catch (err) {
      console.error(err);
    } finally {
      setDeletingFaceId(null);
    }
  };

  const handleDeleteNoFacePhoto = async (photoId) => {
    if (deletingNoFaceId === photoId) return;
    setDeletingNoFaceId(photoId);
    try {
      const resp = await fetch(apiUrl(`/api/admin/no-face-photos/${photoId}`), {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${adminToken}` },
      });
      await parseJsonResponse(resp);
      setNoFacePhotos((prev) => prev.filter((p) => p.id !== photoId));
      setNoFaceTotal((prev) => Math.max(0, prev - 1));
      fetchEventData();
      onEventChanged?.();
    } catch (err) {
      console.error(err);
    } finally {
      setDeletingNoFaceId(null);
    }
  };

  const handleFilterHumansOut = async () => {
    if (filteringNoFace || !event?.id) return;
    setFilteringNoFace(true);
    setFilterNoFaceNotice(null);
    try {
      const resp = await fetch(
        apiUrl(`/api/admin/no-face-photos/filter-humans?event_id=${encodeURIComponent(event.id)}`),
        {
          method: 'POST',
          headers: { Authorization: `Bearer ${adminToken}` },
        }
      );
      const data = await parseJsonResponse(resp);
      setFilterNoFaceNotice(
        `Scanned ${data.checked} photos — removed ${data.removed} with people/faces, kept ${data.remaining} pure decor.`
      );
      await fetchEventData();
      onEventChanged?.();
    } catch (err) {
      setFilterNoFaceNotice(err.message || 'Failed filtering photos');
    } finally {
      setFilteringNoFace(false);
    }
  };

  return (
    <div className="space-y-8">
      {/* Event Workspace Header */}
      <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-6">
        <div className="space-y-2">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#F5C478] transition hover:text-[#F8D493]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            All Events
          </button>

          <h2 className="font-editorial text-3xl leading-none text-[#FAFAFA] sm:text-4xl">
            {event.name}
          </h2>

          <div className="font-tech flex flex-wrap items-center gap-4 text-[11px] uppercase tracking-[0.14em] text-[#A1A1AA]">
            <span className="inline-flex items-center gap-1.5">
              <Calendar className="h-3.5 w-3.5 text-[#F5C478]" />
              {event.event_date || 'No date'}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <User className="h-3.5 w-3.5 text-[#F5C478]" />
              By {event.creator_name || 'Admin'}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => setShowShareModal(true)}
            className="button-primary inline-flex items-center gap-1.5 px-4 py-2 text-xs"
          >
            <QrCode className="h-3.5 w-3.5" />
            Share QR &amp; Link
          </button>
          <button
            type="button"
            onClick={fetchEventData}
            className="button-ghost inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold"
          >
            <RefreshCw className="h-3.5 w-3.5 text-[#F5C478]" />
            Refresh
          </button>
        </div>
      </div>

      {/* Event KPI Strip */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <div className="studio-card rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              Sources
            </span>
            <FolderOpen className="h-4 w-4 text-[#F5C478]" />
          </div>
          <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">{stats.total_folders}</p>
        </div>

        <div className="studio-card rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              Photographs
            </span>
            <Images className="h-4 w-4 text-sky-400" />
          </div>
          <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">
            {stats.total_images.toLocaleString()}
          </p>
        </div>

        <div
          onClick={() => setActiveTab('faces')}
          className="studio-card cursor-pointer rounded-2xl p-5 transition hover:border-emerald-400/35"
        >
          <div className="flex items-center justify-between">
            <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              Indexed Faces
            </span>
            <Users className="h-4 w-4 text-[#34D399]" />
          </div>
          <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">
            {stats.total_faces.toLocaleString()}
          </p>
        </div>

        <div
          onClick={() => setActiveTab('noface')}
          className="studio-card cursor-pointer rounded-2xl p-5 transition hover:border-amber-400/35"
          title="View decor, venue & scenic photos where no faces were detected"
        >
          <div className="flex items-center justify-between">
            <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              No-Face / Decor
            </span>
            <ImageOff className="h-4 w-4 text-amber-300" />
          </div>
          <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">
            {(stats.total_no_face ?? noFaceTotal).toLocaleString()}
          </p>
        </div>

        <div className="studio-card rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
              Active Jobs
            </span>
            <Clock className="h-4 w-4 text-[#F5C478]" />
          </div>
          <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">{stats.processing_queue}</p>
        </div>
      </div>

      {/* The 4 Event Tools (Transferred from Admin Console) */}
      <div className="flex flex-wrap gap-2 border-b border-white/[0.08] pb-4">
        <button
          type="button"
          onClick={() => setActiveTab('drive')}
          className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition ${
            activeTab === 'drive'
              ? 'bg-[#F5C478] text-[#09090B] shadow-lg shadow-[#F5C478]/20'
              : 'border border-white/10 bg-white/[0.03] text-[#A1A1AA] hover:text-white'
          }`}
        >
          <FolderPlus className="h-3.5 w-3.5" />
          Connect Google Drive Album
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('manual')}
          className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition ${
            activeTab === 'manual'
              ? 'bg-[#F5C478] text-[#09090B] shadow-lg shadow-[#F5C478]/20'
              : 'border border-white/10 bg-white/[0.03] text-[#A1A1AA] hover:text-white'
          }`}
        >
          <UploadCloud className="h-3.5 w-3.5" />
          Manual &amp; Live Selfie
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('faces')}
          className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition ${
            activeTab === 'faces'
              ? 'bg-[#F5C478] text-[#09090B] shadow-lg shadow-[#F5C478]/20'
              : 'border border-white/10 bg-white/[0.03] text-[#A1A1AA] hover:text-white'
          }`}
        >
          <UserCheck className="h-3.5 w-3.5" />
          Face Archive ({faces.length})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('noface')}
          className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition ${
            activeTab === 'noface'
              ? 'bg-[#F5C478] text-[#09090B] shadow-lg shadow-[#F5C478]/20'
              : 'border border-white/10 bg-white/[0.03] text-[#A1A1AA] hover:text-white'
          }`}
        >
          <ImageOff className="h-3.5 w-3.5" />
          No-Face / Decor ({noFaceTotal.toLocaleString()})
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('scan')}
          className={`inline-flex items-center gap-2 rounded-full px-5 py-2.5 text-xs font-semibold transition ${
            activeTab === 'scan'
              ? 'bg-[#F5C478] text-[#09090B] shadow-lg shadow-[#F5C478]/20'
              : 'border border-white/10 bg-white/[0.03] text-[#A1A1AA] hover:text-white'
          }`}
        >
          <ScanFace className="h-3.5 w-3.5" />
          Scan &amp; Locate
        </button>
      </div>

      {/* Option 1: Connect Google Drive Album */}
      {activeTab === 'drive' && (
        <div className="space-y-6">
          <form onSubmit={handleIndexFolder} className="studio-card space-y-4 rounded-2xl p-6">
            <div>
              <h3 className="font-editorial text-2xl text-[#FAFAFA]">Connect Google Drive Album</h3>
              <p className="mt-1 text-xs text-[#A1A1AA]">
                Paste any public Drive folder URL—all nested subfolders and images are crawled
                automatically for this event.
              </p>
            </div>

            <div className="flex flex-col gap-3 sm:flex-row">
              <input
                type="url"
                required
                value={driveUrl}
                onChange={(e) => setDriveUrl(e.target.value)}
                placeholder="https://drive.google.com/drive/folders/..."
                className="flex-1 rounded-full border border-white/10 bg-[#09090B] px-5 py-3 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
              />
              <button
                type="submit"
                disabled={submittingDrive}
                className="button-primary shrink-0 px-7 py-3 text-xs"
              >
                {submittingDrive ? 'Queueing...' : 'Index Album'}
              </button>
            </div>

            {driveMessage && (
              <p
                className={`rounded-xl border p-3 text-xs ${
                  driveMessage.type === 'success'
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                    : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
                }`}
              >
                {driveMessage.text}
              </p>
            )}
          </form>

          {/* Event Sources Table */}
          <div className="studio-card overflow-hidden rounded-2xl">
            <div className="border-b border-white/[0.08] px-6 py-4">
              <h3 className="font-editorial text-xl text-[#FAFAFA]">Indexed Albums &amp; Sources</h3>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="font-tech bg-[#09090B]/70 text-[10px] uppercase tracking-[0.16em] text-[#71717A]">
                  <tr>
                    <th className="px-6 py-3.5">Source</th>
                    <th className="px-6 py-3.5">Event Name</th>
                    <th className="px-6 py-3.5">Creator Name</th>
                    <th className="px-6 py-3.5">Images</th>
                    <th className="px-6 py-3.5">Faces</th>
                    <th className="px-6 py-3.5">No-Face</th>
                    <th className="px-6 py-3.5">Status</th>
                    <th className="px-6 py-3.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {!folders.length ? (
                    <tr>
                      <td colSpan={8} className="px-6 py-10 text-center text-sm text-[#A1A1AA]">
                        No albums or portraits added to this event yet.
                      </td>
                    </tr>
                  ) : (
                    folders.map((folder) => (
                      <tr key={folder.id} className="transition hover:bg-white/[0.02]">
                        <td className="px-6 py-4 text-xs font-semibold">
                          {SOURCE_LABELS[folder.source_type] || folder.source_type}
                        </td>
                        <td className="max-w-xs truncate px-6 py-4 text-xs text-[#A1A1AA]">
                          {folder.drive_url ? (
                            <a
                              href={folder.drive_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-medium text-[#F5C478] hover:underline"
                            >
                              {event.name}
                            </a>
                          ) : (
                            <span className="font-medium text-[#FAFAFA]">{event.name}</span>
                          )}
                          {folder.error_message && (
                            <p className="mt-1 text-[11px] text-rose-400">{folder.error_message}</p>
                          )}
                        </td>
                        <td className="px-6 py-4 text-xs text-[#FAFAFA]">
                          {event.creator_name || 'Admin'}
                        </td>
                        <td className="font-tech px-6 py-4 text-xs">
                          {folder.status === 'indexing' && folder.image_count > 0 ? (
                            <span>
                              {folder.processed_images.toLocaleString()} /{' '}
                              {folder.image_count.toLocaleString()}
                              {folder.subfolders_count > 1 && (
                                <span className="ml-1.5 text-[#71717A]">
                                  ({folder.subfolders_count} folders)
                                </span>
                              )}
                            </span>
                          ) : (
                            <span>
                              {folder.image_count.toLocaleString()}
                              {folder.subfolders_count > 1 && (
                                <span className="ml-1.5 text-[#71717A]">
                                  ({folder.subfolders_count} folders)
                                </span>
                              )}
                            </span>
                          )}
                        </td>
                        <td className="font-tech px-6 py-4 text-xs">
                          {folder.face_count.toLocaleString()}
                        </td>
                        <td className="font-tech px-6 py-4 text-xs text-amber-300">
                          {(folder.no_face_count || 0).toLocaleString()}
                        </td>
                        <td className="px-6 py-4">
                          <span
                            className={`font-tech inline-flex rounded-full border px-2.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${
                              STATUS_BADGE[folder.status] || STATUS_BADGE.pending
                            }`}
                          >
                            {folder.status}
                          </span>
                        </td>
                        <td className="px-6 py-4 text-right">
                          <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                            {folder.source_type === 'google_drive' && (
                              <>
                                <select
                                  value={folder.auto_sync_minutes || 0}
                                  onChange={(e) => handleAutoSyncChange(folder.id, e.target.value)}
                                  aria-label="Auto-sync interval"
                                  title="Automatically sync newly uploaded Drive photos on a schedule"
                                  className="font-tech rounded-full border border-white/10 bg-[#09090B] px-2.5 py-1 text-[11px] text-[#E4E4E7] outline-none transition hover:border-[#F5C478]/40"
                                >
                                  <option value={0}>Auto: Off</option>
                                  <option value={10}>Auto: 10m</option>
                                  <option value={15}>Auto: 15m</option>
                                  <option value={30}>Auto: 30m</option>
                                </select>
                                <button
                                  type="button"
                                  onClick={() => handleReindexFolder(folder.id, 'sync_new')}
                                  disabled={
                                    folder.status === 'indexing' || folder.status === 'pending'
                                  }
                                  className="inline-flex items-center gap-1 rounded-full border border-[#F5C478]/35 bg-[#F5C478]/10 px-3 py-1 text-xs font-medium text-[#F5C478] transition hover:bg-[#F5C478]/20 disabled:opacity-40"
                                  title="Fetch only newly added Drive photos without interrupting live guest scans"
                                >
                                  <RefreshCw className="h-3 w-3" />
                                  Sync New
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleReindexFolder(folder.id, 'full')}
                                  disabled={
                                    folder.status === 'indexing' || folder.status === 'pending'
                                  }
                                  className="inline-flex items-center gap-1 rounded-full border border-white/10 px-2.5 py-1 text-[11px] font-medium text-[#A1A1AA] transition hover:border-white/25 hover:text-white disabled:opacity-40"
                                  title="Wipe existing faces and re-index everything from scratch"
                                >
                                  Full Rebuild
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              onClick={() => handleDeleteFolder(folder.id)}
                              className="inline-flex items-center gap-1 rounded-full border border-rose-500/20 px-3 py-1 text-xs font-medium text-rose-300 transition hover:bg-rose-500/15"
                            >
                              <Trash2 className="h-3 w-3" />
                              Delete
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Option 2: Manual & Live Selfie */}
      {activeTab === 'manual' && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <AdminImageUploader
            adminToken={adminToken}
            eventId={event.id}
            onSuccess={() => {
              fetchEventData();
              onEventChanged?.();
            }}
          />
          <AdminCameraCapture
            adminToken={adminToken}
            eventId={event.id}
            onSuccess={() => {
              fetchEventData();
              onEventChanged?.();
            }}
          />
        </div>
      )}

      {/* Option 3: Face Archive */}
      {activeTab === 'faces' && (
        <div className="studio-card rounded-2xl p-6">
          <div className="mb-5 flex items-center justify-between">
            <h3 className="font-editorial text-2xl text-[#FAFAFA]">Indexed Face Embeddings</h3>
            <span className="font-tech text-[11px] uppercase tracking-wider text-[#71717A]">
              Latest {faces.length}
            </span>
          </div>

          {!faces.length ? (
            <p className="py-10 text-center text-sm text-[#A1A1AA]">
              No face embeddings indexed in this event yet. Connect a Google Drive folder or upload a
              portrait.
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {faces.map((face) => (
                <div
                  key={face.id}
                  className="overflow-hidden rounded-2xl border border-white/[0.08] bg-[#09090B]"
                >
                  <div className="aspect-square w-full bg-[#111114]">
                    {face.thumbnail ? (
                      <img
                        src={`data:image/jpeg;base64,${face.thumbnail}`}
                        alt={face.label || face.image_filename}
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-full items-center justify-center text-xs text-[#71717A]">
                        No Crop
                      </div>
                    )}
                  </div>

                  <div className="space-y-2.5 p-3">
                    {editingFaceId === face.id ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="text"
                          value={editLabel}
                          onChange={(e) => setEditLabel(e.target.value)}
                          className="w-full rounded-lg border border-white/15 bg-[#18181D] px-2.5 py-1 text-xs text-white focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => handleSaveFaceEdit(face.id)}
                          className="rounded-lg bg-emerald-500 p-1.5 text-[#09090B] hover:bg-emerald-400"
                          title="Save"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingFaceId(null)}
                          className="rounded-lg bg-white/10 p-1.5 text-[#A1A1AA]"
                          title="Cancel"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <>
                        <div className="flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <p className="truncate text-xs font-semibold text-[#FAFAFA]">
                              {face.label || face.image_filename}
                            </p>
                            <p className="font-tech text-[10px] uppercase tracking-wider text-[#71717A]">
                              {SOURCE_LABELS[face.source_type] || face.source_type}
                            </p>
                          </div>

                          <div className="flex items-center gap-0.5">
                            {face.download_url && (
                              <a
                                href={apiUrl(face.download_url)}
                                download={face.image_filename || 'face-photo.jpg'}
                                className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-white/[0.06] hover:text-emerald-300"
                                title="Download full photo"
                              >
                                <Download className="h-3.5 w-3.5" />
                              </a>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setEditingFaceId(face.id);
                                setEditLabel(face.label || face.image_filename || '');
                              }}
                              className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-white/[0.06] hover:text-white"
                              title="Edit label"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={deletingFaceId === face.id}
                              onClick={() => handleDeleteFace(face.id)}
                              className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-40"
                              title="Delete embedding"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>

                        {face.drive_location && (
                          <div className="flex items-center justify-between gap-1.5 rounded-lg border border-white/[0.06] bg-[#111114] px-2.5 py-1.5 text-[11px] text-[#F5C478]">
                            <span className="flex items-center gap-1 truncate">
                              <MapPin className="h-3 w-3 shrink-0" />
                              <span className="font-tech truncate text-[10px]">
                                {face.drive_location}
                              </span>
                            </span>
                            {face.image_url?.startsWith('http') && (
                              <a
                                href={face.image_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="shrink-0 text-[#A1A1AA] hover:text-white"
                                title="Open in Google Drive"
                              >
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            )}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Option 3B: No-Face / Decor Photos */}
      {activeTab === 'noface' && (
        <div className="studio-card rounded-2xl p-6">
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="font-editorial text-2xl text-[#FAFAFA]">
                Decor &amp; No-Face Photographs
              </h3>
              <p className="mt-1 text-xs text-[#A1A1AA]">
                Pure decor, stage, venue, food, and scenic frames — photos with people or faces
                are filtered out automatically.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              {noFaceTotal > 0 && (
                <button
                  type="button"
                  disabled={filteringNoFace}
                  onClick={handleFilterHumansOut}
                  className="button-ghost inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-[#F5C478] disabled:opacity-50"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${filteringNoFace ? 'animate-spin' : ''}`} />
                  {filteringNoFace ? 'Filtering Humans...' : 'Filter Humans Out'}
                </button>
              )}
              <span className="font-tech text-[11px] uppercase tracking-wider text-[#71717A]">
                Showing {noFacePhotos.length} of {noFaceTotal.toLocaleString()}
              </span>
            </div>
          </div>

          {filterNoFaceNotice && (
            <div className="mb-4 rounded-xl border border-emerald-400/25 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200">
              {filterNoFaceNotice}
            </div>
          )}

          {!noFacePhotos.length ? (
            <p className="py-10 text-center text-sm text-[#A1A1AA]">
              No decor / no-face photos recorded yet. Newly indexed or Full-Rebuild albums
              automatically collect 0-face photos here.
            </p>
          ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {noFacePhotos.map((photo) => (
                <div
                  key={photo.id}
                  className="overflow-hidden rounded-2xl border border-white/[0.08] bg-[#09090B]"
                >
                  <div className="aspect-[4/3] w-full bg-[#111114]">
                    {photo.preview_url ? (
                      <img
                        src={apiUrl(photo.preview_url)}
                        alt={photo.image_filename}
                        loading="lazy"
                        decoding="async"
                        referrerPolicy="no-referrer"
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-full items-center justify-center text-xs text-[#71717A]">
                        No Preview
                      </div>
                    )}
                  </div>

                  <div className="space-y-2.5 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-[#FAFAFA]">
                          {photo.image_filename}
                        </p>
                        <p className="font-tech text-[10px] uppercase tracking-wider text-amber-300/80">
                          No Face / Decor
                        </p>
                      </div>

                      <div className="flex items-center gap-0.5">
                        {photo.download_url && (
                          <a
                            href={apiUrl(photo.download_url)}
                            download={photo.image_filename || 'decor-photo.jpg'}
                            className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-white/[0.06] hover:text-emerald-300"
                            title="Download full photo"
                          >
                            <Download className="h-3.5 w-3.5" />
                          </a>
                        )}
                        <button
                          type="button"
                          disabled={deletingNoFaceId === photo.id}
                          onClick={() => handleDeleteNoFacePhoto(photo.id)}
                          className="rounded-lg p-1.5 text-[#A1A1AA] hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-40"
                          title="Remove from archive"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    {photo.drive_location && (
                      <div className="flex items-center justify-between gap-1.5 rounded-lg border border-white/[0.06] bg-[#111114] px-2.5 py-1.5 text-[11px] text-[#F5C478]">
                        <span className="flex items-center gap-1 truncate">
                          <MapPin className="h-3 w-3 shrink-0" />
                          <span className="font-tech truncate text-[10px]">
                            {photo.drive_location}
                          </span>
                        </span>
                        {photo.image_url?.startsWith('http') && (
                          <a
                            href={photo.image_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="shrink-0 text-[#A1A1AA] hover:text-white"
                            title="Open in Google Drive"
                          >
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Option 4: Scan & Locate */}
      {activeTab === 'scan' && <AdminScanPanel adminToken={adminToken} eventId={event.id} />}

      <ShareEventModal
        event={event}
        isOpen={showShareModal}
        onClose={() => setShowShareModal(false)}
      />
    </div>
  );
}

