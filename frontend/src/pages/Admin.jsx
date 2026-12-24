import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Aperture,
  Calendar,
  Clock,
  FolderOpen,
  Images,
  Lock,
  LogOut,
  Plus,
  QrCode,
  RefreshCw,
  RotateCcw,
  Trash2,
  User,
  Users,
  X,
} from 'lucide-react';
import CreateEventModal from '../components/CreateEventModal';
import EventWorkspace from '../components/EventWorkspace';
import ShareEventModal from '../components/ShareEventModal';
import { apiUrl, parseJsonResponse } from '../api';

export default function Admin() {
  const [token, setToken] = useState(() => sessionStorage.getItem('adminToken') || '');
  const [adminUser, setAdminUser] = useState(() => {
    try {
      const raw = sessionStorage.getItem('adminUser');
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });
  const [authConfig, setAuthConfig] = useState({
    google_oauth_enabled: true,
    google_oauth_only: true,
  });
  const [password, setPassword] = useState('');
  const [authError, setAuthError] = useState('');
  const [authenticating, setAuthenticating] = useState(false);
  const oauthHandledRef = useRef(false);

  const [events, setEvents] = useState([]);
  const [deletedEvents, setDeletedEvents] = useState([]);
  const [stats, setStats] = useState({
    total_events: 0,
    total_images: 0,
    total_faces: 0,
    processing_queue: 0,
  });
  const [selectedEvent, setSelectedEvent] = useState(null);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [shareEvent, setShareEvent] = useState(null);
  const [deleteModal, setDeleteModal] = useState(null); // { event, permanent }
  const [actionLoading, setActionLoading] = useState(false);

  const handleLogout = useCallback(() => {
    const activeToken = sessionStorage.getItem('adminToken') || token;
    sessionStorage.removeItem('adminToken');
    sessionStorage.removeItem('adminUser');
    setToken('');
    setAdminUser(null);
    setEvents([]);
    setSelectedEvent(null);
    if (activeToken) {
      fetch(apiUrl('/api/admin/logout'), {
        method: 'POST',
        headers: { Authorization: `Bearer ${activeToken}` },
      }).catch(() => {});
    }
  }, [token]);

  useEffect(() => {
    fetch(apiUrl('/api/admin/auth/config'))
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => {
        if (cfg) setAuthConfig(cfg);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (oauthHandledRef.current) return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get('code');
    const state = params.get('state');
    const oauthErr = params.get('error');

    if (!code && !oauthErr) return;
    oauthHandledRef.current = true;
    window.history.replaceState({}, '', '/admin');

    if (oauthErr) {
      setAuthError(`Google sign-in cancelled or failed (${oauthErr}).`);
      return;
    }
    if (!code || !state) {
      setAuthError('Incomplete Google OAuth response.');
      return;
    }

    setAuthenticating(true);
    setAuthError('');
    const redirectUri = `${window.location.origin}/admin`;

    fetch(apiUrl('/api/admin/auth/google/callback'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, state, redirect_uri: redirectUri }),
    })
      .then(parseJsonResponse)
      .then((data) => {
        sessionStorage.setItem('adminToken', data.session_token);
        if (data.admin) {
          sessionStorage.setItem('adminUser', JSON.stringify(data.admin));
          setAdminUser(data.admin);
        }
        setToken(data.session_token);
      })
      .catch((err) => {
        setAuthError(err.message || 'Google sign-in failed.');
      })
      .finally(() => {
        setAuthenticating(false);
      });
  }, []);

  useEffect(() => {
    if (!token || adminUser) return;
    fetch(apiUrl('/api/admin/me'), {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((me) => {
        if (me) {
          sessionStorage.setItem('adminUser', JSON.stringify(me));
          setAdminUser(me);
        }
      })
      .catch(() => {});
  }, [token, adminUser]);

  const fetchEvents = useCallback(async () => {
    if (!token) return;
    try {
      const resp = await fetch(apiUrl('/api/admin/events'), {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (resp.status === 401) {
        handleLogout();
        return;
      }
      const data = await parseJsonResponse(resp);
      const nextEvents = data.events || [];
      setEvents(nextEvents);
      setDeletedEvents(data.deleted_events || []);
      setStats(
        data.stats || {
          total_events: 0,
          total_images: 0,
          total_faces: 0,
          processing_queue: 0,
        }
      );
      setSelectedEvent((prev) =>
        prev ? nextEvents.find((ev) => ev.id === prev.id) || null : null
      );
    } catch (err) {
      console.error('Failed loading events:', err);
    }
  }, [token, handleLogout]);

  useEffect(() => {
    fetchEvents();
  }, [fetchEvents]);

  useEffect(() => {
    if (!token || stats.processing_queue === 0) return;
    const id = setInterval(fetchEvents, 3000);
    return () => clearInterval(id);
  }, [token, stats.processing_queue, fetchEvents]);

  const handleGoogleSignIn = async () => {
    setAuthenticating(true);
    setAuthError('');
    try {
      const redirectUri = `${window.location.origin}/admin`;
      const resp = await fetch(
        apiUrl(`/api/admin/auth/google/start?redirect_uri=${encodeURIComponent(redirectUri)}`)
      );
      const data = await parseJsonResponse(resp);
      window.location.href = data.auth_url;
    } catch (err) {
      setAuthError(err.message || 'Could not start Google Sign-In');
      setAuthenticating(false);
    }
  };

  const handleLogin = async (e) => {
    e.preventDefault();
    setAuthenticating(true);
    setAuthError('');

    try {
      const resp = await fetch(apiUrl('/api/admin/authenticate'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      const data = await parseJsonResponse(resp);
      sessionStorage.setItem('adminToken', data.session_token);
      setToken(data.session_token);
      setPassword('');
    } catch (err) {
      setAuthError(err.message || 'Authentication failed');
    } finally {
      setAuthenticating(false);
    }
  };

  const handleConfirmDeleteEvent = async () => {
    if (!deleteModal?.event || actionLoading) return;
    const { event: targetEvent, permanent } = deleteModal;
    setActionLoading(true);
    try {
      const qs = permanent ? '?permanent=true' : '';
      const resp = await fetch(apiUrl(`/api/admin/events/${targetEvent.id}${qs}`), {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      });
      await parseJsonResponse(resp);
      if (selectedEvent?.id === targetEvent.id) setSelectedEvent(null);
      setDeleteModal(null);
      fetchEvents();
    } catch (err) {
      console.error(err);
    } finally {
      setActionLoading(false);
    }
  };

  const handleRestoreEvent = async (eventId) => {
    if (actionLoading) return;
    setActionLoading(true);
    try {
      const resp = await fetch(apiUrl(`/api/admin/events/${eventId}/restore`), {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      });
      await parseJsonResponse(resp);
      fetchEvents();
    } catch (err) {
      console.error(err);
    } finally {
      setActionLoading(false);
    }
  };

  const formatRemainingTime = (seconds) => {
    const secs = Math.max(0, Number(seconds || 0));
    const hrs = Math.floor(secs / 3600);
    const mins = Math.floor((secs % 3600) / 60);
    if (hrs > 0) return `${hrs}h ${mins}m left`;
    if (mins > 0) return `${mins}m left`;
    return 'Expiring soon';
  };

  const isPrivateIpOrigin =
    typeof window !== 'undefined' &&
    /^(\d{1,3}\.){3}\d{1,3}$/.test(window.location.hostname);

  if (!token) {
    return (
      <div className="studio-ambient flex min-h-screen flex-col items-center justify-center bg-[#09090B] px-6 text-[#FAFAFA]">
        <div className="studio-card w-full max-w-md rounded-3xl p-8 sm:p-10">
          <div className="mb-7 flex items-center gap-3.5">
            <div className="flex h-11 w-11 items-center justify-center rounded-full border border-[#F5C478]/40 bg-[#F5C478]/10 text-[#F5C478]">
              <Lock className="h-5 w-5" />
            </div>
            <div>
              <span className="font-tech text-[10px] uppercase tracking-[0.2em] text-[#F5C478]">
                FaceMatch Studio
              </span>
              <h1 className="font-editorial text-3xl leading-none">Administrator Sign In</h1>
            </div>
          </div>

          <div className="space-y-4">
            {authConfig.google_oauth_enabled && (
              <>
                <p className="text-xs leading-relaxed text-[#A1A1AA]">
                  Sign in with an authorized administrator Google account to manage events and
                  albums. Public guest scanning remains open without login.
                </p>

                <button
                  type="button"
                  disabled={authenticating}
                  onClick={handleGoogleSignIn}
                  className="flex w-full items-center justify-center gap-3 rounded-full bg-[#FAFAFA] px-5 py-3.5 text-sm font-semibold text-[#09090B] shadow-xl transition hover:bg-white disabled:opacity-60"
                >
                  <svg className="h-4 w-4" viewBox="0 0 24 24" aria-hidden="true">
                    <path
                      fill="#4285F4"
                      d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
                    />
                    <path
                      fill="#34A853"
                      d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
                    />
                    <path
                      fill="#FBBC05"
                      d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
                    />
                    <path
                      fill="#EA4335"
                      d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
                    />
                  </svg>
                  {authenticating ? 'Verifying Google Account...' : 'Continue with Google'}
                </button>

                {isPrivateIpOrigin && (
                  <div className="rounded-xl border border-[#F5C478]/30 bg-[#F5C478]/10 p-3 text-[11px] leading-relaxed text-[#F8D493]">
                    Google OAuth requires <code className="font-tech">localhost</code> or a domain
                    name. Open{' '}
                    <a
                      href={`https://localhost:${window.location.port || '5173'}/admin`}
                      className="underline font-semibold"
                    >
                      https://localhost:{window.location.port || '5173'}/admin
                    </a>{' '}
                    on your computer to sign in as Admin.
                  </div>
                )}
              </>
            )}

            {!authConfig.google_oauth_only && (
              <form onSubmit={handleLogin} className="space-y-4 pt-2">
                <div>
                  <label className="font-tech mb-1.5 block text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
                    Access Passphrase
                  </label>
                  <input
                    type="password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full rounded-xl border border-white/10 bg-[#09090B] px-4 py-3 text-sm text-[#FAFAFA] placeholder-[#52525B] focus:border-[#F5C478]/60 focus:outline-none"
                  />
                </div>
                <button
                  type="submit"
                  disabled={authenticating}
                  className="button-primary w-full py-3.5 text-xs"
                >
                  {authenticating ? 'Verifying...' : 'Unlock Studio Console'}
                </button>
              </form>
            )}

            {authError && (
              <p className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
                {authError}
              </p>
            )}
          </div>

          <div className="mt-7 text-center">
            <Link to="/" className="text-xs font-medium text-[#A1A1AA] transition hover:text-white">
              &larr; Return to FaceMatch Home
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="studio-ambient min-h-screen bg-[#09090B] text-[#FAFAFA]">
      <header className="sticky top-0 z-20 border-b border-white/[0.07] bg-[#09090B]/85 backdrop-blur-xl">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3.5">
            <Link
              to="/"
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#A1A1AA] transition hover:text-white"
            >
              <ArrowLeft className="h-4 w-4 text-[#F5C478]" />
              Home
            </Link>
            <span className="text-white/15">/</span>
            <button
              type="button"
              onClick={() => setSelectedEvent(null)}
              className="flex items-center gap-2 text-left"
            >
              <Aperture className="h-4 w-4 text-[#F5C478]" />
              <span className="text-sm font-bold tracking-tight">Studio Console</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {adminUser?.email && (
              <div className="hidden items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1 sm:inline-flex">
                {adminUser.picture && (
                  <img
                    src={adminUser.picture}
                    alt={adminUser.name || adminUser.email}
                    className="h-5 w-5 rounded-full object-cover"
                    referrerPolicy="no-referrer"
                  />
                )}
                <span className="font-tech max-w-[180px] truncate text-[11px] text-[#A1A1AA]">
                  {adminUser.email}
                </span>
              </div>
            )}
            <button
              type="button"
              onClick={() => setShowCreateModal(true)}
              className="button-primary inline-flex items-center gap-1.5 px-4 py-1.5 text-xs"
            >
              <Plus className="h-3.5 w-3.5" />
              Event
            </button>
            <button
              type="button"
              onClick={fetchEvents}
              className="button-ghost inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold"
            >
              <RefreshCw className="h-3.5 w-3.5 text-[#F5C478]" />
              Sync
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/10 px-3.5 py-1.5 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/20"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-8 px-6 py-8">
        {selectedEvent ? (
          <EventWorkspace
            adminToken={token}
            event={selectedEvent}
            onBack={() => setSelectedEvent(null)}
            onUnauthorized={handleLogout}
            onEventChanged={fetchEvents}
          />
        ) : (
          <>
            {/* Studio Overview KPIs */}
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <div className="studio-card rounded-2xl p-5">
                <div className="flex items-center justify-between">
                  <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
                    Events
                  </span>
                  <FolderOpen className="h-4 w-4 text-[#F5C478]" />
                </div>
                <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">
                  {stats.total_events}
                </p>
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

              <div className="studio-card rounded-2xl p-5">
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

              <div className="studio-card rounded-2xl p-5">
                <div className="flex items-center justify-between">
                  <span className="font-tech text-[10px] uppercase tracking-[0.16em] text-[#A1A1AA]">
                    Active Jobs
                  </span>
                  <Clock className="h-4 w-4 text-[#F5C478]" />
                </div>
                <p className="font-editorial mt-2 text-4xl text-[#FAFAFA]">
                  {stats.processing_queue}
                </p>
              </div>
            </div>

            {/* Events Header + + Event Action */}
            <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-6">
              <div>
                <span className="font-tech text-[10px] uppercase tracking-[0.2em] text-[#F5C478]">
                  Event Workspaces
                </span>
                <h2 className="font-editorial mt-1 text-3xl text-[#FAFAFA]">
                  Create &amp; Manage Events
                </h2>
                <p className="mt-1 text-xs text-[#A1A1AA]">
                  Every event contains its own Google Drive Album connector, Manual &amp; Live
                  Selfie tools, Face Archive, and Scan &amp; Locate workspace.
                </p>
              </div>

              <button
                type="button"
                onClick={() => setShowCreateModal(true)}
                className="button-primary inline-flex items-center gap-2 px-6 py-3 text-sm !font-extrabold tracking-wide"
              >
                <Plus className="h-4 w-4" strokeWidth={3} />
                Event
              </button>
            </div>

            {/* Events Grid */}
            {!events.length ? (
              <div className="studio-card rounded-3xl p-12 text-center">
                <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-full border border-[#F5C478]/35 bg-[#F5C478]/10 text-[#F5C478]">
                  <Plus className="h-6 w-6" />
                </div>
                <h3 className="font-editorial text-3xl text-[#FAFAFA]">No events created yet</h3>
                <p className="mx-auto mt-2 max-w-md text-sm text-[#A1A1AA]">
                  Click <strong>+ Event</strong> to enter the event name, date, and creator name,
                  then connect Google Drive albums or upload portraits inside the event.
                </p>
                <button
                  type="button"
                  onClick={() => setShowCreateModal(true)}
                  className="button-primary mt-6 inline-flex items-center gap-2 px-7 py-3 text-sm !font-extrabold tracking-wide"
                >
                  <Plus className="h-4 w-4" strokeWidth={3} />
                  Event
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3">
                {events.map((ev) => (
                  <div
                    key={ev.id}
                    onClick={() => setSelectedEvent(ev)}
                    className="studio-card group cursor-pointer rounded-2xl p-6 transition hover:border-[#F5C478]/45"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <span className="font-tech inline-flex items-center gap-1.5 text-[10px] uppercase tracking-[0.16em] text-[#F5C478]">
                          <Calendar className="h-3 w-3" />
                          {ev.event_date || 'No date'}
                        </span>
                        <h3 className="font-editorial mt-1.5 truncate text-2xl text-[#FAFAFA]">
                          {ev.name}
                        </h3>
                        <p className="mt-1 inline-flex items-center gap-1.5 text-xs text-[#A1A1AA]">
                          <User className="h-3 w-3 text-[#71717A]" />
                          {ev.creator_name}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setDeleteModal({ event: ev, permanent: false });
                        }}
                        className="rounded-full border border-rose-500/20 p-2 text-rose-300 opacity-80 transition hover:bg-rose-500/15 hover:opacity-100"
                        title="Delete event"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    <div className="mt-5 grid grid-cols-4 gap-2 rounded-xl border border-white/[0.06] bg-[#09090B]/70 p-3 text-center">
                      <div>
                        <p className="font-tech text-[9px] uppercase tracking-wider text-[#71717A]">
                          Albums
                        </p>
                        <p className="font-tech mt-0.5 text-sm font-semibold text-[#FAFAFA]">
                          {ev.sources_count}
                        </p>
                      </div>
                      <div>
                        <p className="font-tech text-[9px] uppercase tracking-wider text-[#71717A]">
                          Photos
                        </p>
                        <p className="font-tech mt-0.5 text-sm font-semibold text-[#FAFAFA]">
                          {ev.image_count.toLocaleString()}
                        </p>
                      </div>
                      <div>
                        <p className="font-tech text-[9px] uppercase tracking-wider text-[#71717A]">
                          Faces
                        </p>
                        <p className="font-tech mt-0.5 text-sm font-semibold text-emerald-300">
                          {ev.face_count.toLocaleString()}
                        </p>
                      </div>
                      <div>
                        <p className="font-tech text-[9px] uppercase tracking-wider text-[#71717A]">
                          No-Face
                        </p>
                        <p className="font-tech mt-0.5 text-sm font-semibold text-amber-300">
                          {(ev.no_face_count || 0).toLocaleString()}
                        </p>
                      </div>
                    </div>

                    <div className="mt-5 flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setShareEvent(ev);
                        }}
                        className="button-ghost inline-flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-semibold"
                      >
                        <QrCode className="h-3.5 w-3.5 text-[#F5C478]" />
                        QR / Link
                      </button>

                      <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#F5C478]">
                        Open Workspace
                        <ArrowRight className="h-4 w-4 transition group-hover:translate-x-1" />
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* Recently Deleted (24-Hour Restore Window) */}
            {deletedEvents.length > 0 && (
              <div className="studio-card mt-8 rounded-2xl border-rose-500/20 p-6">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] pb-3.5">
                  <div>
                    <span className="font-tech text-[10px] uppercase tracking-[0.18em] text-rose-300">
                      24-Hour Recycle Bin
                    </span>
                    <h3 className="font-editorial mt-1 text-2xl text-[#FAFAFA]">
                      Recently Deleted Events ({deletedEvents.length})
                    </h3>
                    <p className="mt-0.5 text-xs text-[#A1A1AA]">
                      Restore within 24 hours to recover the event &amp; indexed faces, or delete
                      permanently. Expired items erase automatically.
                    </p>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                  {deletedEvents.map((ev) => (
                    <div
                      key={ev.id}
                      className="flex flex-col justify-between rounded-2xl border border-white/[0.08] bg-[#09090B]/80 p-5"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-tech inline-flex items-center gap-1 rounded-full border border-amber-400/30 bg-amber-500/10 px-2.5 py-0.5 text-[10px] uppercase tracking-wider text-amber-300">
                            <Clock className="h-3 w-3" />
                            {formatRemainingTime(ev.remaining_seconds)}
                          </span>
                          <span className="font-tech text-[10px] text-[#71717A]">
                            {ev.event_date || 'No date'}
                          </span>
                        </div>

                        <h4 className="font-editorial mt-2.5 truncate text-xl text-[#FAFAFA]">
                          {ev.name}
                        </h4>
                        <p className="mt-1 text-xs text-[#A1A1AA]">
                          {ev.image_count.toLocaleString()} photos &bull;{' '}
                          {ev.face_count.toLocaleString()} faces
                        </p>
                      </div>

                      <div className="mt-4 flex items-center gap-2 pt-3 border-t border-white/[0.06]">
                        <button
                          type="button"
                          disabled={actionLoading}
                          onClick={() => handleRestoreEvent(ev.id)}
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-3 py-2 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/25 disabled:opacity-50"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Restore
                        </button>
                        <button
                          type="button"
                          disabled={actionLoading}
                          onClick={() => setDeleteModal({ event: ev, permanent: true })}
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-full border border-rose-500/35 bg-rose-500/15 px-3 py-2 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/25 disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete Forever
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </main>

      <CreateEventModal
        adminToken={token}
        isOpen={showCreateModal}
        onClose={() => setShowCreateModal(false)}
        onCreated={(createdEvent) => {
          setShowCreateModal(false);
          fetchEvents();
          setSelectedEvent(createdEvent);
        }}
      />

      <ShareEventModal
        event={shareEvent}
        isOpen={Boolean(shareEvent)}
        onClose={() => setShareEvent(null)}
      />

      {/* Delete / Permanent Delete Confirmation Pop-up */}
      {deleteModal?.event && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/85 p-4 backdrop-blur-lg"
          onClick={() => !actionLoading && setDeleteModal(null)}
        >
          <div
            className="studio-card relative w-full max-w-md rounded-3xl p-6 sm:p-7"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-4 flex items-center justify-between border-b border-white/[0.08] pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-full border border-rose-500/40 bg-rose-500/15 text-rose-400">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <div>
                  <span className="font-tech text-[10px] uppercase tracking-[0.18em] text-rose-300">
                    {deleteModal.permanent ? 'Irreversible Action' : 'Confirm Delete'}
                  </span>
                  <h2 className="font-editorial text-2xl leading-none text-[#FAFAFA]">
                    {deleteModal.permanent ? 'Permanently Delete Event?' : 'Delete Event?'}
                  </h2>
                </div>
              </div>

              <button
                type="button"
                disabled={actionLoading}
                onClick={() => setDeleteModal(null)}
                className="rounded-full border border-white/10 bg-white/[0.04] p-2 text-[#A1A1AA] transition hover:text-white"
                aria-label="Close confirmation"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="text-sm leading-relaxed text-[#E4E4E7]">
              {deleteModal.permanent ? (
                <>
                  Are you sure you want to <strong>permanently delete</strong>{' '}
                  <span className="text-[#F5C478]">{deleteModal.event.name}</span>? All indexed
                  faces and albums will be erased immediately and cannot be restored.
                </>
              ) : (
                <>
                  Do you want to delete{' '}
                  <span className="font-semibold text-[#F5C478]">{deleteModal.event.name}</span>?
                  It will stay in <strong>Recently Deleted</strong> for{' '}
                  <strong>24 hours</strong> so you can restore it or delete it permanently.
                </>
              )}
            </p>

            <div className="mt-6 flex items-center justify-end gap-2.5">
              <button
                type="button"
                disabled={actionLoading}
                onClick={() => setDeleteModal(null)}
                className="button-ghost px-5 py-2.5 text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={actionLoading}
                onClick={handleConfirmDeleteEvent}
                className="inline-flex items-center gap-1.5 rounded-full bg-rose-600 px-5 py-2.5 text-xs font-semibold text-white transition hover:bg-rose-500 disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {actionLoading
                  ? 'Deleting...'
                  : deleteModal.permanent
                    ? 'Permanently Delete'
                    : 'Yes, Delete Event'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
