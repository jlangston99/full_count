/*
 * FILE GUIDE — App.jsx
 * What this is: Root router and app shell — sidebar, header, sim controls, and all page routes.
 * What the user sees: The full commissioner UI with navigation, season header, and page content area.
 * API endpoints: GET /api/season/state (incl. save_name); POST /api/sim/* (via SimMenu);
 *   POST/GET /api/world/repair (SIM-459 Settings → Repair save)
 */
// --- Section: Imports ---
import {
  Link,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useParams,
} from 'react-router-dom'
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'

import BackendDownBanner from './components/BackendDownBanner.jsx'
import BackendUnreachableShell from './components/BackendUnreachableShell.jsx'
import BackNav from './components/BackNav.jsx'
import ContextSwitcher from './components/ContextSwitcher.jsx'
import { ErrorState, LoadingState, PageErrorBoundary } from './components/AppSection.jsx'
import LogoMissingBanner from './components/LogoMissingBanner.jsx'
import LogoUsageScope from './components/LogoUsageScope.jsx'
import Sidebar from './components/Sidebar.jsx'
import SimInProgressBanner from './components/SimInProgressBanner.jsx'
import SimMenu from './components/SimMenu.jsx'
import SimNotice from './components/SimNotice.jsx'
import StallBanner from './components/StallBanner.jsx'
import WorldFileDialog from './components/WorldFileDialog.jsx'
import { ActionButton, AuthoringDialog, useConfirmDialog } from './components/AuthoringKit.jsx'
import { collapseToggleClass } from './components/CollapsibleSection.jsx'
import {
  clearJsonCache,
  getJson,
  postJson,
  refreshAfterSim,
  setJsonCacheSaveId,
  useApiAction,
  useJson,
} from './lib/api.js'
import { APP_DISPLAY_NAME } from './lib/branding.js'
import { CollapsePrefsProvider } from './lib/collapsePrefs.jsx'
import { useCollapsePrefs } from './lib/collapsePrefs.js'
import { DEV_RESTART_HINT, isBackendUnreachableError } from './lib/devRecovery.js'
import {
  isDocumentFullscreen,
  readPreferFullscreen,
  toggleDocumentFullscreen,
  writePreferFullscreen,
} from './lib/fullscreen.js'
import { formatSeasonHeader } from './lib/format.js'
import { activeEventName } from './lib/seasonEvents.js'
import { isJobHeartbeatStalled } from './lib/stallDetection.js'
import { applySkin, readStoredSkinId, SKINS } from './lib/skins.js'
import { extractGamesFromPayload, extractHighlightsFromPayload, primarySimHeadline } from './lib/simResults.js'
import {
  formatSimInProgressMessage,
  hydrateSimBusyFromActivePayload,
} from './lib/simBusyStatus.js'
import { createNextEventKeydownHandler, nextEventOption } from './lib/simControls.js'
import {
  checkBackendReachable,
  fetchWorldStatus,
  importWorld,
  isNeedsSaveError,
  loadWorld,
  saveAsTemplate,
  saveWorld,
} from './lib/world.js'

const Calendar = lazy(() => import('./pages/Calendar.jsx'))
const Schedule = lazy(() => import('./pages/Schedule.jsx'))
const CreateLeague = lazy(() => import('./pages/CreateLeague.jsx'))
const CreateRegions = lazy(() => import('./pages/CreateRegions.jsx'))
const CreateTournament = lazy(() => import('./pages/CreateTournament.jsx'))
const CreateTeam = lazy(() => import('./pages/CreateTeam.jsx'))
const EditLeague = lazy(() => import('./pages/EditLeague.jsx'))
const EditTournament = lazy(() => import('./pages/EditTournament.jsx'))
const GameDetail = lazy(() => import('./pages/GameDetail.jsx'))
const History = lazy(() => import('./pages/History.jsx'))
const Almanac = lazy(() => import('./pages/Almanac.jsx'))
const YearInReview = lazy(() => import('./pages/YearInReview.jsx'))
const YearlyReport = lazy(() => import('./pages/YearlyReport.jsx'))
const HallOfFame = lazy(() => import('./pages/HallOfFame.jsx'))
const HallOfFamePlaque = lazy(() => import('./pages/HallOfFamePlaque.jsx'))
const RecordBooks = lazy(() => import('./pages/RecordBooks.jsx'))
const Home = lazy(() => import('./pages/Home.jsx'))
const Leaderboards = lazy(() => import('./pages/Leaderboards.jsx'))
const LeaderboardDetail = lazy(() => import('./pages/LeaderboardDetail.jsx'))
const LeagueDetail = lazy(() => import('./pages/LeagueDetail.jsx'))
const Leagues = lazy(() => import('./pages/Leagues.jsx'))
const News = lazy(() => import('./pages/News.jsx'))
const Transactions = lazy(() => import('./pages/Transactions.jsx'))
const FranchiseMap = lazy(() => import('./pages/FranchiseMap.jsx'))
const NextEventResults = lazy(() => import('./pages/NextEventResults.jsx'))
const Player = lazy(() => import('./pages/Player.jsx'))
const Players = lazy(() => import('./pages/Players.jsx'))
const Amateurs = lazy(() => import('./pages/Amateurs.jsx'))
const FreeAgents = lazy(() => import('./pages/FreeAgents.jsx'))
const Standings = lazy(() => import('./pages/Standings.jsx'))
const TeamDetail = lazy(() => import('./pages/TeamDetail.jsx'))
const Ballpark = lazy(() => import('./pages/Ballpark.jsx'))
const Ballparks = lazy(() => import('./pages/Ballparks.jsx'))
const CreateBallpark = lazy(() => import('./pages/CreateBallpark.jsx'))
const CreateNation = lazy(() => import('./pages/CreateNation.jsx'))
const CreatePlayer = lazy(() => import('./pages/CreatePlayer.jsx'))
const EditBallpark = lazy(() => import('./pages/EditBallpark.jsx'))
const ClubRankings = lazy(() => import('./pages/ClubRankings.jsx'))
const Nations = lazy(() => import('./pages/Nations.jsx'))
const NationDetail = lazy(() => import('./pages/NationDetail.jsx'))
const Teams = lazy(() => import('./pages/Teams.jsx'))
const Tournament = lazy(() => import('./pages/Tournament.jsx'))
const TournamentFamily = lazy(() => import('./pages/TournamentFamily.jsx'))
const EntityEdit = lazy(() => import('./pages/EntityEdit.jsx'))
const PlayerSkillsEdit = lazy(() => import('./pages/PlayerSkillsEdit.jsx'))
const WorldGate = lazy(() => import('./pages/WorldGate.jsx'))
const WorldRules = lazy(() => import('./pages/WorldRules.jsx'))
const LogoManagement = lazy(() => import('./pages/LogoManagement.jsx'))


// --- Section: Constants ---
const SIDEBAR_COLLAPSED_KEY = 'ootp-sidebar-collapsed'
const ACTIVE_JOB_POLL_MS = 1200
/** Keep watching the interactive advance lock even when no bulk job is queued. */
const IDLE_JOB_POLL_MS = 2500
/** Re-check sim heartbeat stall without waiting for the next job poll. */
const JOB_STALL_TICK_MS = 5_000

/**
 * Read whether the sidebar was collapsed from a previous visit.
 */
function readSidebarCollapsed() {
  try {
    return localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '1'
  } catch {
    return false
  }
}

/**
 * Main app chrome — sidebar, header, sim menu, and page outlet.
 */
function ShellLayout() {
  const navigate = useNavigate()
  const seasonState = useJson('/api/season/state')
  const tournaments = useJson('/api/tournaments')
  const seasonCalendar = useJson(
    seasonState.data?.season ? `/api/calendar/${seasonState.data.season}` : null,
  )
  const currentEventName = useMemo(
    () =>
      activeEventName({
        name: seasonState.data?.active_event_name,
        season: seasonState.data?.season,
        phase: seasonState.data?.current_phase,
        tournaments: tournaments.data || [],
      }),
    [seasonState.data, tournaments.data],
  )
  const simAction = useApiAction(async (option) => postJson(option.path, option.body))
  const { sectionsCollapsed, setSectionsCollapsed } = useCollapsePrefs()
  const [simNotice, setSimNotice] = useState(null)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => readSidebarCollapsed())
  const [skinId, setSkinId] = useState(() => readStoredSkinId())
  const [activeJob, setActiveJob] = useState(null)
  const [interactiveAdvance, setInteractiveAdvance] = useState(null)
  const [jobPollNonce, setJobPollNonce] = useState(0)
  const [undoAvailable, setUndoAvailable] = useState(false)
  const [undoBusy, setUndoBusy] = useState(false)
  const [failedSimOption, setFailedSimOption] = useState(null)
  const [isFullscreen, setIsFullscreen] = useState(() => isDocumentFullscreen())
  const [preferFullscreen, setPreferFullscreen] = useState(() => readPreferFullscreen())
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [repairJob, setRepairJob] = useState(null)
  const [repairError, setRepairError] = useState(null)
  const [stallClockMs, setStallClockMs] = useState(() => Date.now())
  const lastProgressRefresh = useRef(0)
  const trackedJobId = useRef(null)
  const lastCompletedJobId = useRef(null)
  const lastSimOptionRef = useRef(null)
  const [worldDialog, setWorldDialog] = useState(null)
  const [worldBusy, setWorldBusy] = useState(false)
  const [worldError, setWorldError] = useState(null)
  const [dirtyPrompt, setDirtyPrompt] = useState(null)
  const [resumeAfterSave, setResumeAfterSave] = useState(null)
  /** In-app milestone warning — native confirm exits Fullscreen API. */
  const [milestoneWarning, setMilestoneWarning] = useState(null)
  const { requestConfirm, confirmDialog } = useConfirmDialog()

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, sidebarCollapsed ? '1' : '0')
    } catch {
      // ignore storage errors
    }
  }, [sidebarCollapsed])

  useEffect(() => {
    applySkin(skinId)
  }, [skinId])

  useEffect(() => {
    function onFullscreenChange() {
      const active = isDocumentFullscreen()
      setIsFullscreen(active)
      if (!active) {
        setPreferFullscreen(false)
      }
    }
    document.addEventListener('fullscreenchange', onFullscreenChange)
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange)
  }, [])

  useEffect(() => {
    writePreferFullscreen(preferFullscreen)
  }, [preferFullscreen])

  useEffect(() => {
    if (!preferFullscreen || isDocumentFullscreen()) {
      return undefined
    }
    let cancelled = false
    ;(async () => {
      try {
        await toggleDocumentFullscreen()
        if (!cancelled) setIsFullscreen(isDocumentFullscreen())
      } catch {
        // Browsers often block auto-fullscreen until a user gesture.
      }
    })()
    return () => {
      cancelled = true
    }
  }, [preferFullscreen])

  function requestSimBusyRehydrate() {
    setJobPollNonce((value) => value + 1)
  }

  // Poll bulk jobs + interactive next-event lock so the UI shows busy before another click.
  // jobPollNonce bump restarts this effect after save/load/refresh so state re-hydrates from the server.
  useEffect(() => {
    let cancelled = false
    let timer = null
    let clearFinishedTimer = null

    function scheduleNextPoll(busy) {
      if (cancelled) {
        return
      }
      timer = window.setTimeout(pollActiveJob, busy ? ACTIVE_JOB_POLL_MS : IDLE_JOB_POLL_MS)
    }

    async function pollActiveJob() {
      try {
        const payload = await getJson('/api/sim/jobs/active')
        if (cancelled) {
          return
        }
        // Always re-hydrate lock/job busy from the server (survives remount / save / refresh).
        const hydrated = hydrateSimBusyFromActivePayload(payload)
        setInteractiveAdvance(hydrated.interactiveAdvance)
        const serverBusy = hydrated.serverBusy
        if (hydrated.activeJob) {
          trackedJobId.current = hydrated.activeJob.id
          setActiveJob(hydrated.activeJob)
          const now = Date.now()
          if (now - lastProgressRefresh.current > 4000) {
            lastProgressRefresh.current = now
            refreshAfterSim()
          }
          scheduleNextPoll(true)
          return
        }

        const followId = trackedJobId.current
        if (followId && lastCompletedJobId.current !== followId) {
          const finished = await getJson(`/api/sim/jobs/${followId}`)
          const finishedJob = finished?.job
          if (finishedJob && ['completed', 'failed', 'cancelled'].includes(finishedJob.status)) {
            lastCompletedJobId.current = finishedJob.id
            trackedJobId.current = null
            setActiveJob(finishedJob)
            refreshAfterSim()
            if (finishedJob.status === 'completed') {
              const checkpoint =
                finishedJob.result_payload?.last_event ||
                finishedJob.result_payload?.result?.last_event ||
                finishedJob.result_payload?.result
              setFailedSimOption(null)
              setSimNotice({
                message:
                  finishedJob.job_type === 'offseason_confirm'
                    ? 'Offseason confirm complete.'
                    : checkpoint?.needs_confirm
                      ? 'Offseason is open. Work the checklist on Calendar, then confirm to leave.'
                      : finishedJob.progress_message || 'Bulk simulation complete.',
                highlights: [],
                gameId: null,
                failed: false,
              })
            } else if (finishedJob.status === 'failed' || finishedJob.status === 'cancelled') {
              const retryOption = lastSimOptionRef.current
              if (retryOption) {
                setFailedSimOption(retryOption)
              }
              setSimNotice({
                message:
                  finishedJob.job_type === 'offseason_confirm'
                    ? finishedJob.error_message || 'Offseason confirm failed. The season was not advanced.'
                    : finishedJob.status === 'cancelled'
                      ? finishedJob.error_message || 'Bulk simulation was cancelled.'
                      : finishedJob.error_message || 'Bulk simulation failed. Re-run the last sim action.',
                highlights: [],
                gameId: null,
                failed: true,
              })
            }
            clearFinishedTimer = window.setTimeout(() => {
              if (!cancelled) {
                setActiveJob(null)
              }
            }, finishedJob.status === 'failed' || finishedJob.status === 'cancelled' ? 0 : 2500)
            scheduleNextPoll(serverBusy)
            return
          }
          scheduleNextPoll(true)
          return
        }

        setActiveJob(null)
        scheduleNextPoll(serverBusy)
      } catch {
        scheduleNextPoll(true)
      }
    }

    pollActiveJob()
    return () => {
      cancelled = true
      if (timer) {
        window.clearTimeout(timer)
      }
      if (clearFinishedTimer) {
        window.clearTimeout(clearFinishedTimer)
      }
    }
  }, [jobPollNonce])

  // Browser refresh / bfcache / tab focus: re-fetch lock instead of trusting stale React flags.
  // pageshow always rehydrates (full reload remounts ShellLayout; bfcache may not remount).
  useEffect(() => {
    function onPageShow() {
      requestSimBusyRehydrate()
    }
    function onVisibilityChange() {
      if (document.visibilityState === 'visible') {
        requestSimBusyRehydrate()
      }
    }
    window.addEventListener('pageshow', onPageShow)
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      window.removeEventListener('pageshow', onPageShow)
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [])

  const saveName = seasonState.data?.save_name || 'Worldwide Federation'
  const currentEventAbbr = useMemo(() => {
    const kind = seasonState.data?.schedule_kind
    const phase = seasonState.data?.current_phase
    if (kind === 'league' || phase === 'league') return 'LEAGUE'
    if (kind === 'family' || kind === 'wbl') return 'BXII'
    if (kind === 'offseason') return 'OFF'
    const name = currentEventName
    const match = (tournaments.data || []).find(
      (row) => row.name === name || Number(row.id) === Number(seasonState.data?.active_tournament_id),
    )
    if (match?.abbreviation) return String(match.abbreviation).toUpperCase()
    if (kind === 'playoffs') return 'PO'
    if (kind === 'gac') return 'GAC'
    return null
  }, [seasonState.data, tournaments.data, currentEventName])

  useEffect(() => {
    document.title = `${saveName} · ${APP_DISPLAY_NAME}`
  }, [saveName])

  const jobRunning = Boolean(activeJob && (activeJob.status === 'queued' || activeJob.status === 'running'))
  const interactiveBusy = Boolean(interactiveAdvance?.busy)
  const jobStalled = jobRunning && isJobHeartbeatStalled(activeJob, stallClockMs)
  const simBusy = simAction.loading || jobRunning || interactiveBusy || undoBusy
  const simInProgressMessage = formatSimInProgressMessage({
    interactive: interactiveAdvance,
    job: jobRunning ? activeJob : null,
    clientLoading: simAction.loading && !jobRunning && !interactiveBusy,
  })
  const handleSimRef = useRef(null)

  useEffect(() => {
    if (!jobRunning) {
      return undefined
    }
    const timer = window.setInterval(() => setStallClockMs(Date.now()), JOB_STALL_TICK_MS)
    return () => window.clearInterval(timer)
  }, [jobRunning])

  async function handleToggleFullscreen(nextPrefer = null) {
    try {
      const next = await toggleDocumentFullscreen()
      setIsFullscreen(next)
      if (nextPrefer != null) {
        setPreferFullscreen(Boolean(nextPrefer))
      } else {
        setPreferFullscreen(next)
      }
    } catch {
      // Browser may deny fullscreen outside a user gesture or unsupported context.
    }
  }

  async function refreshUndoStatus() {
    try {
      const payload = await getJson('/api/sim/undo')
      setUndoAvailable(Boolean(payload?.available))
    } catch {
      setUndoAvailable(false)
    }
  }

  useEffect(() => {
    if (!jobRunning && !interactiveBusy) {
      const handle = setTimeout(() => {
        refreshUndoStatus()
      }, 0)
      return () => clearTimeout(handle)
    }
    return undefined
  }, [jobRunning, interactiveBusy])

  useEffect(() => {
    const onKeyDown = createNextEventKeydownHandler({
      getSimBusy: () => simBusy,
      onTrigger: () => {
        handleSimRef.current?.(nextEventOption)
      },
    })
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [simBusy])

  // --- Section: Simulation handlers ---
  /**
   * Run a simulation option. Sync next-event refreshes immediately; async bulk jobs poll.
   * When the next step enters offseason, open Calendar for the checklist instead of a popup.
   */
  async function runSimOption(option) {
    lastSimOptionRef.current = option
    setFailedSimOption(null)
    try {
      const payload = await simAction.execute(option)
      if (payload?.async && payload?.job) {
        trackedJobId.current = payload.job.id
        setActiveJob(payload.job)
        setJobPollNonce((value) => value + 1)
        setSimNotice({
          message: `Bulk sim started: ${option.label || payload.job.job_type}`,
          highlights: [],
          gameId: null,
          failed: false,
        })
        refreshUndoStatus()
        return
      }
      if (
        payload?.needs_confirm ||
        payload?.checkpoint === 'offseason_confirm' ||
        payload?.last_event?.needs_confirm ||
        payload?.last_event?.checkpoint === 'offseason_confirm'
      ) {
        const reportYear =
          Number(
            payload?.yearly_report_season ??
              payload?.last_event?.yearly_report_season ??
              payload?.payload?.yearly_report_season,
          ) ||
          Number(payload?.season ?? payload?.last_event?.season ?? seasonState.data?.season) - 1 ||
          Number(seasonState.data?.season) - 1
        setSimNotice({
          message: 'Season complete. Review the yearly report, then work the offseason checklist on Calendar.',
          highlights: [],
          gameId: null,
        })
        refreshAfterSim()
        navigate(reportYear > 0 ? `/yearly-report/${reportYear}` : '/calendar')
        return
      }
      const yearlyReportPath =
        payload?.yearly_report_path ||
        payload?.payload?.yearly_report_path ||
        payload?.last_event?.yearly_report_path
      const yearlyReportSeason =
        payload?.yearly_report_season ||
        payload?.payload?.yearly_report_season ||
        payload?.last_event?.yearly_report_season
      if (
        yearlyReportPath ||
        payload?.result_type === 'season_end' ||
        payload?.last_event?.result_type === 'season_end'
      ) {
        const reportYear =
          Number(yearlyReportSeason) ||
          Number(String(yearlyReportPath || '').split('/').pop()) ||
          Number(payload?.season ?? payload?.last_event?.season) ||
          Number(seasonState.data?.season) - 1
        setSimNotice({
          message: 'Season complete. Opening the yearly report — save as PDF or download the CSV appendix.',
          highlights: [],
          gameId: null,
        })
        refreshAfterSim()
        navigate(reportYear > 0 ? `/yearly-report/${reportYear}` : '/calendar')
        return
      }
      const games = extractGamesFromPayload(payload?.payload || payload)
      const highlights = extractHighlightsFromPayload(payload)
      setSimNotice({
        message: primarySimHeadline(payload) || payload?.message || 'Simulation advanced.',
        highlights,
        gameId: games?.[0]?.game_id || games?.[0]?.id || null,
      })
      refreshAfterSim()
      refreshUndoStatus()
    } catch (err) {
      if (lastSimOptionRef.current) {
        setFailedSimOption(lastSimOptionRef.current)
        setSimNotice({
          message: err?.message || 'Simulation request failed. You can retry the last action.',
          highlights: [],
          gameId: null,
          failed: true,
        })
      } else {
        setSimNotice(null)
      }
    }
  }

  function handleRetryLastSim() {
    const option = failedSimOption || lastSimOptionRef.current
    if (!option || simBusy) {
      return
    }
    setFailedSimOption(null)
    void handleSim(option)
  }

  /**
   * Run a sim option. Pending offseason sends the commissioner to Calendar instead of a popup.
   * Milestone warnings use an in-app dialog so Fullscreen API mode is not exited.
   */
  async function handleSim(option) {
    if (seasonState.data?.offseason_pending) {
      navigate('/calendar')
      setSimNotice({
        message: 'Offseason is open. Work the checklist on Calendar, then confirm to leave.',
        highlights: [],
        gameId: null,
      })
      return
    }
    const milestone = option?.body?.milestone
    if (milestone === 'end_stage' || milestone === 'end_tournament') {
      try {
        const preview = await getJson(`/api/sim/milestone-preview?milestone=${encodeURIComponent(milestone)}`)
        if (preview?.warning) {
          setMilestoneWarning({ warning: preview.warning, option })
          return
        }
      } catch {
        // Preview is advisory; proceed if unavailable.
      }
    }
    await runSimOption(option)
  }

  function dismissMilestoneWarning() {
    setMilestoneWarning(null)
  }

  function confirmMilestoneWarning() {
    const pending = milestoneWarning?.option
    setMilestoneWarning(null)
    if (pending) {
      void runSimOption(pending)
    }
  }

  handleSimRef.current = handleSim

  async function handleUndoLastSim() {
    if (simBusy || !undoAvailable) {
      return
    }
    setUndoBusy(true)
    setSimNotice(null)
    try {
      const payload = await postJson('/api/sim/undo')
      setUndoAvailable(Boolean(payload?.available))
      setSimNotice({
        message: payload?.message || (payload?.restored ? 'Restored the world to before the last sim.' : 'No sim step to undo.'),
        highlights: [],
        gameId: null,
      })
      refreshAfterSim()
      seasonState.reload()
    } catch (err) {
      setSimNotice({
        message: err?.message || 'Could not undo the last sim.',
        highlights: [],
        gameId: null,
      })
    } finally {
      setUndoBusy(false)
      refreshUndoStatus()
    }
  }

  async function handleCancelJob() {
    if (!activeJob?.id) {
      return
    }
    try {
      const payload = await postJson(`/api/sim/jobs/${activeJob.id}/cancel`)
      setActiveJob(payload?.job || activeJob)
    } catch {
      // ignore cancel errors; poll will refresh state
    }
  }

  const repairRunning = Boolean(repairJob?.running)

  useEffect(() => {
    if (!repairRunning) {
      return undefined
    }
    let cancelled = false
    async function pollRepair() {
      try {
        const payload = await getJson('/api/world/repair')
        if (cancelled) return
        const job = payload?.job || null
        setRepairJob(job)
        if (job && !job.running && job.status === 'completed') {
          refreshAfterSim()
        }
      } catch {
        // ignore poll errors
      }
    }
    pollRepair()
    const timer = setInterval(pollRepair, 1000)
    return () => {
      cancelled = true
      clearInterval(timer)
    }
  }, [repairRunning])

  async function handleRepairSave() {
    setRepairError(null)
    try {
      const payload = await postJson('/api/world/repair', {})
      setRepairJob(payload?.job || null)
      setSettingsOpen(true)
    } catch (err) {
      setRepairError(err?.message || 'Could not start save repair.')
    }
  }

  async function handleCancelRepair() {
    try {
      const payload = await postJson('/api/world/repair/cancel', {})
      setRepairJob(payload?.job || repairJob)
    } catch {
      // poll will refresh
    }
  }

  async function openLoadFlow() {
    setWorldError(null)
    try {
      const status = await fetchWorldStatus()
      if (status.dirty) {
        setDirtyPrompt({ resume: 'load' })
        return
      }
      setWorldDialog('load')
    } catch (err) {
      setWorldError(err.message || 'Could not check world status.')
      setWorldDialog('load')
    }
  }

  async function handleWorldSaveConfirm({ name }) {
    if (worldBusy) {
      return
    }
    setWorldBusy(true)
    setWorldError(null)
    try {
      try {
        await checkBackendReachable()
      } catch {
        setWorldError(
          `Backend is not reachable. In the start-dev.ps1 supervisor press R (or B), or run: ${DEV_RESTART_HINT}`,
        )
        return
      }
      await saveWorld(name)
      setWorldDialog(null)
      setSimNotice({ message: `Saved “${name}”.`, gameId: null })
      seasonState.reload()
      requestSimBusyRehydrate()
      if (resumeAfterSave) {
        const next = resumeAfterSave
        setResumeAfterSave(null)
        setWorldDialog(next)
      }
    } catch (err) {
      setWorldError(err.message || 'Save failed.')
    } finally {
      setWorldBusy(false)
    }
  }

  async function handleWorldTemplateConfirm({ name }) {
    setWorldBusy(true)
    setWorldError(null)
    try {
      await saveAsTemplate(name)
      setWorldDialog(null)
      setSimNotice({ message: `Template “${name}” saved.`, gameId: null })
    } catch (err) {
      setWorldError(err.message || 'Could not save template.')
    } finally {
      setWorldBusy(false)
    }
  }

  async function handleWorldLoadConfirm({ path, newName, isTemplate }) {
    setWorldBusy(true)
    setWorldError(null)
    try {
      const status = await loadWorld({
        path,
        newName: isTemplate ? newName : null,
        confirmDiscard: true,
        overwrite: false,
      })
      setWorldDialog(null)
      clearJsonCache()
      setJsonCacheSaveId(status)
      refreshAfterSim()
      seasonState.reload()
      refreshUndoStatus()
      requestSimBusyRehydrate()
      setSimNotice({ message: 'World loaded.', gameId: null })
    } catch (err) {
      if (err.code === 'exists' || err.payload?.detail?.code === 'exists') {
        const ok = await requestConfirm({
          title: 'Overwrite save?',
          message: 'That save already exists. Overwrite it?',
        })
        if (ok) {
          try {
            const status = await loadWorld({
              path,
              newName: isTemplate ? newName : null,
              confirmDiscard: true,
              overwrite: true,
            })
            setWorldDialog(null)
            clearJsonCache()
            setJsonCacheSaveId(status)
            refreshAfterSim()
            seasonState.reload()
            refreshUndoStatus()
            requestSimBusyRehydrate()
            setSimNotice({ message: 'World loaded.', gameId: null })
            return
          } catch (retryErr) {
            setWorldError(retryErr.message || 'Load failed.')
            return
          }
        }
      }
      setWorldError(err.message || 'Load failed.')
    } finally {
      setWorldBusy(false)
    }
  }

  async function handleWorldImportConfirm({ file, name, loadImmediately }) {
    if (!file) return
    setWorldBusy(true)
    setWorldError(null)
    try {
      const result = await importWorld({
        file,
        dest: 'saves',
        name,
        overwrite: false,
        confirmDiscard: true,
        loadImmediately: Boolean(loadImmediately),
      })
      setWorldDialog(null)
      if (result.loaded) {
        clearJsonCache()
        setJsonCacheSaveId(result.status || result)
        refreshAfterSim()
        seasonState.reload()
        refreshUndoStatus()
        requestSimBusyRehydrate()
        setSimNotice({ message: `Imported and loaded “${result.name}”.`, gameId: null })
      } else {
        setSimNotice({ message: `Imported “${result.name}” into saves.`, gameId: null })
      }
    } catch (err) {
      if (err.code === 'exists' || err.payload?.detail?.code === 'exists') {
        const ok = await requestConfirm({
          title: 'Overwrite save?',
          message: 'That save already exists. Overwrite it?',
        })
        if (ok) {
          try {
            const result = await importWorld({
              file,
              dest: 'saves',
              name,
              overwrite: true,
              confirmDiscard: true,
              loadImmediately: Boolean(loadImmediately),
            })
            setWorldDialog(null)
            if (result.loaded) {
              clearJsonCache()
              setJsonCacheSaveId(result.status || result)
              refreshAfterSim()
              seasonState.reload()
              refreshUndoStatus()
              requestSimBusyRehydrate()
              setSimNotice({ message: `Imported and loaded “${result.name}”.`, gameId: null })
            } else {
              setSimNotice({ message: `Imported “${result.name}” into saves.`, gameId: null })
            }
            return
          } catch (retryErr) {
            setWorldError(retryErr.message || 'Import failed.')
            return
          }
        }
      }
      if (isNeedsSaveError(err)) {
        setDirtyPrompt({ resume: 'import' })
        return
      }
      setWorldError(err.message || 'Import failed.')
    } finally {
      setWorldBusy(false)
    }
  }

  async function handleDirtyPrompt(choice) {
    const resume = dirtyPrompt?.resume
    setDirtyPrompt(null)
    if (choice === 'cancel') {
      setResumeAfterSave(null)
      return
    }
    if (choice === 'save') {
      setResumeAfterSave(resume === 'import' ? 'import' : resume === 'load' ? 'load' : null)
      setWorldDialog('save')
      return
    }
    // discard
    if (resume === 'load') {
      setWorldDialog('load')
    }
    if (resume === 'import') {
      setWorldDialog('import')
    }
  }

  return (
    <div className="min-h-screen bg-paper text-ink">
      <div className="flex min-h-screen w-full">
        <div
          className={[
            // xl expanded: 280px column reserves gutter while Sidebar is position:fixed (SIM-400).
            'grid min-h-screen w-full',
            sidebarCollapsed ? 'xl:grid-cols-1' : 'xl:grid-cols-[280px_1fr]',
          ].join(' ')}
        >
          <div className="print:hidden">
          <Sidebar
            open={sidebarOpen}
            collapsed={sidebarCollapsed}
            onClose={() => setSidebarOpen(false)}
            saveName={saveName}
            onSaveWorld={() => {
              if (worldBusy) {
                return
              }
              setWorldError(null)
              setWorldDialog('save')
            }}
            saveBusy={worldBusy}
            onLoadWorld={openLoadFlow}
            onSaveAsTemplate={() => {
              setWorldError(null)
              setWorldDialog('template')
            }}
            onImportWorld={() => {
              setWorldError(null)
              setWorldDialog('import')
            }}
            tournaments={tournaments.data}
            tournamentsLoaded={Boolean(tournaments.data) || (!tournaments.loading && !tournaments.data)}
          />
          <button
            type="button"
            onClick={() => setSidebarCollapsed((value) => !value)}
            aria-expanded={!sidebarCollapsed}
            aria-label={sidebarCollapsed ? 'Expand navigation' : 'Collapse navigation'}
            title={sidebarCollapsed ? 'Expand nav' : 'Collapse nav'}
            data-sidebar-collapse
            className={[
              collapseToggleClass,
              'fixed top-2 z-50 hidden h-8 w-8 items-center justify-center p-0 text-base leading-none print:hidden xl:inline-flex',
              'transition-[left,transform,border-color,color] duration-200',
              sidebarCollapsed ? 'left-0 translate-x-0' : 'left-[300px] -translate-x-1/2',
            ].join(' ')}
          >
            {sidebarCollapsed ? '▸' : '◂'}
          </button>
          </div>
          <main className="relative flex min-w-0 flex-col">
            <header className="sticky top-0 z-30 border-b border-rule bg-paper-raised print:hidden">
              <div
                className={[
                  'flex flex-col gap-2 px-4 py-2 lg:flex-row lg:items-center lg:justify-between lg:px-6',
                  sidebarCollapsed ? '' : 'xl:pl-11',
                ].join(' ')}
              >
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <BackNav
                      className="inline-flex h-9 items-center border border-rule bg-paper-raised px-3 text-xs font-semibold uppercase tracking-[0.16em] text-ink transition hover:border-rule-strong hover:bg-paper-deep"
                      fallbackTo="/"
                    />
                    <button
                      type="button"
                      onClick={() => setSidebarOpen(true)}
                      className="inline-flex h-9 items-center border border-rule bg-paper-raised px-3 text-xs font-semibold uppercase tracking-[0.16em] text-ink-muted xl:hidden"
                    >
                      Menu
                    </button>
                    <button
                      type="button"
                      onClick={() => setSectionsCollapsed((value) => !value)}
                      aria-pressed={sectionsCollapsed}
                      className="inline-flex h-9 items-center border border-rule bg-paper-raised px-3 text-xs font-semibold uppercase tracking-[0.16em] text-ink-muted transition hover:border-rule-strong hover:text-ink"
                    >
                      {sectionsCollapsed ? 'SHOW' : 'HIDE'}
                    </button>
                    <div className="relative">
                      <button
                        type="button"
                        onClick={() => setSettingsOpen((value) => !value)}
                        aria-expanded={settingsOpen}
                        className="inline-flex h-9 items-center border border-rule bg-paper-raised px-3 text-xs font-semibold uppercase tracking-[0.16em] text-ink-muted transition hover:border-rule-strong hover:text-ink"
                      >
                        Settings
                      </button>
                      {settingsOpen ? (
                        <div className="absolute left-0 top-full z-40 mt-1 min-w-[16rem] border border-rule bg-paper-raised p-3 shadow-lg shadow-black/30">
                          <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                            Settings
                          </p>
                          <label className="block space-y-1 text-xs font-semibold uppercase tracking-[0.16em] text-ink-muted">
                            <span>Theme</span>
                            <select
                              value={skinId}
                              onChange={(event) => setSkinId(event.target.value)}
                              className="mt-1 h-9 w-full border border-rule bg-paper-deep px-2 text-xs font-semibold text-ink"
                            >
                              {SKINS.map((skin) => (
                                <option key={skin.id} value={skin.id}>
                                  {skin.label}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="mt-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.16em] text-ink-muted">
                            <input
                              type="checkbox"
                              checked={preferFullscreen || isFullscreen}
                              onChange={async (event) => {
                                const enabled = event.target.checked
                                setPreferFullscreen(enabled)
                                if (enabled !== isFullscreen) {
                                  await handleToggleFullscreen(enabled)
                                }
                              }}
                            />
                            Fullscreen
                          </label>
                          <div className="mt-3 border-t border-rule pt-3">
                            <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.18em] text-ink-faint">
                              Save
                            </p>
                            <p className="mb-2 text-[11px] leading-snug text-ink-muted normal-case tracking-normal font-normal">
                              Schema updates run on load. Full data repair is intentional and can take a while on large saves.
                            </p>
                            {repairRunning ? (
                              <div className="space-y-2" role="status" aria-live="polite">
                                <p className="text-[11px] text-ink">
                                  {repairJob?.message || 'Repairing…'}
                                  {typeof repairJob?.pct === 'number' ? ` (${repairJob.pct}%)` : ''}
                                </p>
                                <button
                                  type="button"
                                  onClick={handleCancelRepair}
                                  className="inline-flex h-8 w-full items-center justify-center border border-danger/40 bg-paper-deep px-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger hover:bg-danger-soft"
                                >
                                  Cancel repair
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                onClick={handleRepairSave}
                                disabled={simBusy}
                                className="inline-flex h-8 w-full items-center justify-center border border-rule bg-paper-deep px-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-ink transition hover:border-rule-strong hover:text-ink disabled:opacity-50"
                              >
                                Repair save
                              </button>
                            )}
                            {repairError ? (
                              <p className="mt-2 text-[11px] text-danger">{repairError}</p>
                            ) : null}
                            {!repairRunning && repairJob?.status === 'completed' ? (
                              <p className="mt-2 text-[11px] text-ink-muted">{repairJob.message}</p>
                            ) : null}
                            {!repairRunning && repairJob?.status === 'failed' ? (
                              <p className="mt-2 text-[11px] text-danger">{repairJob.message || 'Repair failed.'}</p>
                            ) : null}
                          </div>
                        </div>
                      ) : null}
                    </div>
                    <PageErrorBoundary>
                      <ContextSwitcher />
                    </PageErrorBoundary>
                    <p className="truncate text-sm text-ink-muted">
                      {formatSeasonHeader(seasonState.data, currentEventName)}
                    </p>
                  {simInProgressMessage ? (
                    <div
                      className={[
                        'flex flex-wrap items-center gap-2 text-xs font-semibold',
                        jobStalled ? 'text-warning' : 'text-link',
                      ].join(' ')}
                      role="status"
                      aria-live="polite"
                    >
                      <span>
                        {jobStalled ? 'Stalled — ' : ''}
                        {simInProgressMessage}
                      </span>
                      {jobRunning ? (
                        <button
                          type="button"
                          onClick={handleCancelJob}
                          className="border border-danger/40 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger hover:bg-danger-soft"
                        >
                          Cancel
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
                <div className="flex shrink-0 flex-col items-start gap-2 lg:items-end">
                    <SimMenu
                      loading={simBusy}
                      onSim={handleSim}
                      onUndo={handleUndoLastSim}
                      undoAvailable={undoAvailable}
                      undoBusy={undoBusy}
                      currentPhase={seasonState.data?.current_phase}
                      scheduleKind={seasonState.data?.schedule_kind}
                      currentEventName={currentEventName}
                      currentEventAbbr={currentEventAbbr}
                      calendarRows={seasonCalendar.data || []}
                    />
                    {seasonState.data?.offseason_pending ? (
                      <div className="flex flex-wrap items-center gap-3">
                        <Link
                          to={`/yearly-report/${Number(seasonState.data.season) - 1}`}
                          className="text-xs font-semibold uppercase tracking-[0.18em] text-link hover:text-link-hover"
                        >
                          Yearly report
                        </Link>
                        <Link
                          to="/calendar"
                          className="text-xs font-semibold uppercase tracking-[0.18em] text-link hover:text-link-hover"
                        >
                          Offseason checklist
                        </Link>
                      </div>
                    ) : null}
                  {simAction.error && !simNotice?.failed ? (
                    <p className="text-xs text-danger">{simAction.error.message}</p>
                  ) : null}
                  {simNotice ? (
                    <SimNotice
                      notice={simNotice}
                      onDismiss={() => {
                        setSimNotice(null)
                        setFailedSimOption(null)
                      }}
                      onRetry={simNotice.failed && (failedSimOption || lastSimOptionRef.current) ? handleRetryLastSim : null}
                      retryLabel={
                        failedSimOption?.label || lastSimOptionRef.current?.label
                          ? `Retry: ${failedSimOption?.label || lastSimOptionRef.current?.label}`
                          : 'Retry last sim'
                      }
                    />
                  ) : null}
                </div>
              </div>
            </header>
            <LogoUsageScope>
            <div className="min-w-0 flex-1 px-4 py-6 md:px-6 xl:px-8">
                <div className="space-y-6">
                  <BackendDownBanner />
                  {repairRunning ? (
                    <div
                      className="flex flex-wrap items-center justify-between gap-3 border border-rule bg-paper-raised px-4 py-3 text-sm text-ink"
                      role="status"
                      aria-live="polite"
                    >
                      <span>
                        Repairing save
                        {repairJob?.step ? `: ${repairJob.step}` : ''}
                        {typeof repairJob?.pct === 'number' ? ` (${repairJob.pct}%)` : ''}
                      </span>
                      <button
                        type="button"
                        onClick={handleCancelRepair}
                        className="border border-danger/40 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-danger hover:bg-danger-soft"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : null}
                  <SimInProgressBanner
                    message={simInProgressMessage}
                    onCancel={jobRunning ? handleCancelJob : null}
                  />
                  <StallBanner
                    jobStalled={jobStalled}
                    onRetry={() => setJobPollNonce((value) => value + 1)}
                  />
                  <LogoMissingBanner />
                  <PageErrorBoundary>
                    <Suspense fallback={<LoadingState label="Loading page..." />}>
                      <Outlet context={{ simBusy, interactiveAdvance, simInProgressMessage, activeJob }} />
                    </Suspense>
                  </PageErrorBoundary>
                </div>
            </div>
            </LogoUsageScope>
          </main>
        </div>
      </div>

      <WorldFileDialog
        open={worldDialog === 'save'}
        mode="save"
        initialName={saveName}
        busy={worldBusy}
        error={worldError}
        onClose={() => setWorldDialog(null)}
        onConfirm={handleWorldSaveConfirm}
      />
      <WorldFileDialog
        open={worldDialog === 'load'}
        mode="load"
        initialName={saveName}
        busy={worldBusy}
        error={worldError}
        onClose={() => setWorldDialog(null)}
        onConfirm={handleWorldLoadConfirm}
      />
      <WorldFileDialog
        open={worldDialog === 'template'}
        mode="template"
        initialName={`${saveName} Template`}
        busy={worldBusy}
        error={worldError}
        onClose={() => setWorldDialog(null)}
        onConfirm={handleWorldTemplateConfirm}
      />
      <WorldFileDialog
        open={worldDialog === 'import'}
        mode="import"
        initialName=""
        busy={worldBusy}
        error={worldError}
        onClose={() => setWorldDialog(null)}
        onConfirm={handleWorldImportConfirm}
      />
      <AuthoringDialog
        open={Boolean(dirtyPrompt)}
        title="Save current game?"
        message="You have unsaved changes. Save before loading or importing another world?"
      >
        <div className="flex flex-wrap gap-3">
          <ActionButton tone="accent" onClick={() => handleDirtyPrompt('save')}>
            Save
          </ActionButton>
          <ActionButton onClick={() => handleDirtyPrompt('discard')}>
            Don&apos;t Save
          </ActionButton>
          <ActionButton onClick={() => handleDirtyPrompt('cancel')}>Cancel</ActionButton>
        </div>
      </AuthoringDialog>
      <AuthoringDialog
        open={Boolean(milestoneWarning)}
        title="Confirm bulk simulation"
        message={milestoneWarning?.warning || ''}
        onClose={dismissMilestoneWarning}
      >
        <div className="flex flex-wrap justify-end gap-3">
          <ActionButton onClick={dismissMilestoneWarning}>Cancel</ActionButton>
          <ActionButton tone="accent" onClick={confirmMilestoneWarning}>
            Continue
          </ActionButton>
        </div>
      </AuthoringDialog>
      {confirmDialog}
    </div>
  )
}

/**
 * Legacy /qualifiers URL redirect to tournaments berths tab.
 */
function BerthsRedirect() {
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  const season = params.get('season')
  const target = season ? `/tournaments?season=${season}` : '/tournaments'
  return <Navigate to={target} replace />
}

/**
 * Redirect old qualifiers route to tournament berths hash.
 */
function TournamentQualifiersRedirect() {
  const { tournamentId } = useParams()
  return <Navigate to={`/tournaments/${tournamentId}#berths`} replace />
}

/**
 * Old yearbook URLs land on the combined history page for that year.
 */

/**
 * Sidebar /yearly-report with no year → prior completed season.
 */
function YearlyReportIndexRedirect() {
  const seasonState = useJson('/api/season/state')
  const season = Number(seasonState.data?.season)
  const target = season > 1 ? `/yearly-report/${season - 1}` : '/history'
  return <Navigate to={target} replace />
}

function AlmanacYearRedirect() {
  const { season } = useParams()
  return <Navigate to={season ? `/history?season=${season}` : '/history'} replace />
}

/**
 * Catch-all route redirecting unknown paths to home.
 */
function NotFound() {
  return <Navigate to="/" replace />
}

function LazyEntityEdit({ entity }) {
  return <EntityEdit entity={entity} />
}

/**
 * Redirect into the gate when no world is active.
 * On world/status 502 / unreachable, keep a dark recoverable shell (SIM-462).
 */
function WorldGuard({ children }) {
  const [status, setStatus] = useState(null)
  const [error, setError] = useState(null)
  const [checking, setChecking] = useState(false)
  const [probeNonce, setProbeNonce] = useState(0)

  const [seenProbeNonce, setSeenProbeNonce] = useState(probeNonce)
  if (seenProbeNonce !== probeNonce) {
    setSeenProbeNonce(probeNonce)
    setChecking(true)
  }

  useEffect(() => {
    let cancelled = false
    fetchWorldStatus()
      .then((payload) => {
        if (!cancelled) {
          setStatus(payload)
          setError(null)
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setStatus(null)
          setError(err || new Error('Failed to check world status.'))
        }
      })
      .finally(() => {
        if (!cancelled) setChecking(false)
      })
    return () => {
      cancelled = true
    }
  }, [probeNonce])

  useEffect(() => {
    if (status?.has_active) {
      setJsonCacheSaveId(status)
    }
  }, [status])

  if (error) {
    if (isBackendUnreachableError(error)) {
      return (
        <BackendUnreachableShell
          error={error}
          checking={checking}
          onRetry={() => setProbeNonce((value) => value + 1)}
          heading="Cannot reach world status"
        />
      )
    }
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper px-4 py-10 text-ink">
        <div className="mx-auto w-full max-w-2xl space-y-4">
          <BackendDownBanner />
          <ErrorState error={error} onRetry={() => setProbeNonce((value) => value + 1)} />
        </div>
      </div>
    )
  }
  if (!status) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-ink">
        <LoadingState label="Loading world..." />
      </div>
    )
  }
  if (!status.has_active) {
    return <Navigate to="/gate" replace />
  }
  return children
}

// --- Section: Route table ---
/**
 * Root component defining all routes inside CollapsePrefsProvider.
 */
function App() {
  return (
    <CollapsePrefsProvider>
      <Routes>
        <Route
          path="/gate"
          element={
            <PageErrorBoundary>
              <Suspense fallback={<LoadingState label="Loading..." />}>
                <WorldGate />
              </Suspense>
            </PageErrorBoundary>
          }
        />
        <Route
          path="/"
          element={
            <PageErrorBoundary>
              <WorldGuard>
                <ShellLayout />
              </WorldGuard>
            </PageErrorBoundary>
          }
        >
        <Route index element={<Home />} />
        <Route path="create-league" element={<CreateLeague />} />
        <Route path="create-regions" element={<CreateRegions />} />
        <Route path="confirm-region-locations" element={<Navigate to="/create-regions" replace />} />
        <Route path="create-tournament" element={<CreateTournament />} />
        <Route path="world-rules" element={<WorldRules />} />
        <Route path="logo-management" element={<LogoManagement />} />
        <Route path="franchise-map" element={<FranchiseMap />} />
        <Route path="leagues" element={<Leagues />} />
        <Route path="teams" element={<Teams />} />
        <Route path="nations" element={<Nations />} />
        <Route path="players/amateurs" element={<Amateurs />} />
        <Route path="players/free-agents" element={<FreeAgents />} />
        <Route path="players" element={<Players />} />
        <Route path="news" element={<News />} />
        <Route path="transactions" element={<Transactions />} />
        <Route path="history" element={<History />} />
        <Route path="almanac" element={<AlmanacYearRedirect />} />
        <Route path="almanac/year/:season" element={<AlmanacYearRedirect />} />
        <Route path="review/:year" element={<YearInReview />} />
        <Route path="yearly-report" element={<YearlyReportIndexRedirect />} />
        <Route path="yearly-report/:year" element={<YearlyReport />} />
        <Route path="hof/players/:playerId" element={<HallOfFamePlaque />} />
        <Route path="hof" element={<HallOfFame />} />
        <Route path="records/league/:leagueId" element={<RecordBooks />} />
        <Route path="records" element={<RecordBooks />} />
        <Route path="almanac/league/:leagueId/:season" element={<Almanac />} />
        <Route path="almanac/tournament/:tournamentId" element={<Almanac />} />
        <Route path="leagues/:leagueId/edit" element={<EditLeague />} />
        <Route path="leagues/:leagueId" element={<LeagueDetail />} />
        <Route path="teams/new" element={<CreateTeam />} />
        <Route path="teams/:teamId/edit" element={<LazyEntityEdit entity="team" />} />
        <Route path="teams/:teamId" element={<TeamDetail />} />
        <Route path="parks" element={<Ballparks />} />
        <Route path="parks/create" element={<CreateBallpark />} />
        <Route path="parks/:parkId/edit" element={<EditBallpark />} />
        <Route path="parks/:parkId" element={<Ballpark />} />
        <Route path="nations/create" element={<CreateNation />} />
        <Route path="nations/:nationId/edit" element={<LazyEntityEdit entity="nation" />} />
        <Route path="nations/:nationId" element={<NationDetail />} />
        <Route path="players/create" element={<CreatePlayer />} />
        <Route path="players/:playerId/edit-skills" element={<PlayerSkillsEdit />} />
        <Route path="players/:playerId/edit" element={<LazyEntityEdit entity="player" />} />
        <Route path="players/:playerId" element={<Player />} />
        <Route path="games/:gameId" element={<GameDetail />} />
        <Route path="standings" element={<Standings />} />
        <Route path="club-rankings" element={<ClubRankings />} />
        <Route path="leaderboards/:side/:stat" element={<LeaderboardDetail />} />
        <Route path="leaderboards" element={<Leaderboards />} />
        <Route path="tournaments" element={<Tournament />} />
        <Route path="tournaments/family/:familyKey" element={<TournamentFamily />} />
        <Route path="tournaments/:tournamentId/edit" element={<EditTournament />} />
        <Route path="tournaments/:tournamentId/qualifiers" element={<TournamentQualifiersRedirect />} />
        <Route path="tournaments/:tournamentId" element={<Tournament />} />
        <Route path="calendar" element={<Calendar />} />
        <Route path="schedule" element={<Schedule />} />
        <Route path="qualifiers" element={<BerthsRedirect />} />
        <Route path="gac" element={<BerthsRedirect />} />
        <Route path="gac/qualifiers" element={<BerthsRedirect />} />
        <Route path="results/latest" element={<NextEventResults />} />
        <Route path="*" element={<NotFound />} />
      </Route>
      </Routes>
    </CollapsePrefsProvider>
  )
}

export default App
