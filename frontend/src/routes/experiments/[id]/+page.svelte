<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import { page } from '$app/state';
	import { env } from '$env/dynamic/public';
	import { AlertTriangle, Pause, Play, Plus, RefreshCw, Square, Trash2 } from '@lucide/svelte';
	import api from '$lib/api';
	import { toast } from '$lib/toast';
	import { formatApiError } from '$lib/apiError';
	import DefinitionEditor from '$lib/components/experiments/DefinitionEditor.svelte';
	import WorkflowBuilder from '$lib/components/experiments/WorkflowBuilder.svelte';
	import RunDetails from '$lib/components/experiments/RunDetails.svelte';
	import ResultChart from '$lib/components/experiments/ResultChart.svelte';
	import { userInfo } from '$lib/auth';

	const experimentId = $derived(Number(page.params.id));
	type Tab = 'dashboard' | 'definition' | 'workflows' | 'calibrations' | 'members';
	let tab = $state<Tab>('dashboard');

	let exp: any = $state(null);
	let loading = $state(true);
	let workflows: any[] = $state([]);
	let schedules: any[] = $state([]);
	let runs: any[] = $state([]);
	const RUN_STATUSES = ['running', 'pending', 'paused', 'stopping', 'suspended', 'completed', 'stopped', 'failed', 'tripped', 'needs_operator'];
	let runStatusFilter = $state('all');
	const filteredRuns = $derived(
		runStatusFilter === 'all' ? runs : runs.filter((r: any) => r.effective_status === runStatusFilter)
	);
	let versions: any[] = $state([]);
	let artifacts: any[] = $state([]);
	let jobs: any[] = $state([]);
	let scripts: any[] = $state([]);
	let members: any[] = $state([]);
	let allDetectors: any[] = $state([]);
	let allSensors: any[] = $state([]);
	let detectorNames: string[] = $state([]);
	let detectorStatus: Record<string, any> = $state({});

	// Dashboard live state
	let selectedRunId: number | null = $state(null);
	let followLive = true;
	let wsConnected = $state(false);
	let lastAdjustment: any = $state(null);
	let tripMessage: string | null = $state(null);
	let ws: WebSocket | null = null;
	let wsReconnectTimer: ReturnType<typeof setTimeout> | undefined;
	let wsRetryDelay = 3000;
	let wsLastMessage = 0;
	let destroyed = false;
	let pollTimer: ReturnType<typeof setInterval> | undefined;
	let pollInFlight = false;
	let pollError: string | null = $state(null);

	// Run details (files + log)
	let detailRun: any = $state(null);
	let dashboardDetails = $state(false);

	const selectedRun = $derived(runs.find((r) => r.id === selectedRunId) ?? runs.find((r) => r.live) ?? runs[0] ?? null);
	const detectorChannels = $derived(
		detectorNames.flatMap((name) => {
			const det = allDetectors.find((d: any) => d.name === name);
			return (det?.channels ?? [])
				.filter((c: any) => c.kind === 'hv')
				.map((c: any) => ({
					detector: name,
					label: c.label,
					power_supply_id: c.power_supply_id,
					slot: c.slot,
					channel: c.channel,
					working_value: c.working_value
				}));
		})
	);

	function apiBase(): string {
		return `${env.PUBLIC_API_URL || 'http://localhost'}:${env.PUBLIC_API_PORT || '8000'}`;
	}

	function badge(status: string | undefined) {
		const map: Record<string, string> = {
			running: 'badge-success',
			completed: 'badge-info',
			stopped: 'badge-neutral',
			tripped: 'badge-error',
			failed: 'badge-error',
			paused: 'badge-warning',
			acquiring: 'badge-success',
			paused_hold: 'badge-warning',
			pending: 'badge-ghost',
			proposed: 'badge-warning',
			applied: 'badge-success',
			rejected: 'badge-error',
			finished: 'badge-success',
			// detector states, same as the detector control page
			on: 'badge-success',
			standby: 'badge-info',
			off: 'badge-neutral',
			ramping: 'badge-warning',
			trip: 'badge-error',
			error: 'badge-error',
			undefined: 'badge-ghost'
		};
		return map[status ?? ''] ?? 'badge-ghost';
	}

	function channelBadge(channel: any): string {
		if (channel.error || channel.tripped) return 'badge-error';
		if (channel.ramping) return 'badge-warning';
		if (channel.is_on) return 'badge-success';
		return 'badge-neutral';
	}

	function channelState(channel: any): string {
		if (channel.error) return 'error';
		if (channel.tripped) return 'tripped';
		if (channel.ramping) return 'ramping';
		return channel.is_on ? 'on' : 'off';
	}

	function fmtNumber(value: any): string {
		return value === null || value === undefined ? '—' : Number(value).toFixed(2);
	}

	function fmtDuration(value: number | null | undefined): string {
		if (value === null || value === undefined) return '—';
		const total = Math.max(0, Math.round(value));
		const h = Math.floor(total / 3600);
		const m = Math.floor((total % 3600) / 60);
		const s = total % 60;
		return `${h > 0 ? `${h}:` : ''}${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
	}

	function progressPercent(progress: any): number | null {
		if (!progress) return null;
		if (progress.duration_s) return Math.min(100, (100 * (progress.elapsed_s ?? 0)) / progress.duration_s);
		if (progress.max_events) return Math.min(100, (100 * (progress.events ?? 0)) / progress.max_events);
		if (progress.points_total) return Math.min(100, (100 * ((progress.point_index ?? 0) + 1)) / progress.points_total);
		return null;
	}

	function voltageLabel(progress: any): string | null {
		const v = progress?.voltages;
		if (v === null || v === undefined) return null;
		if (typeof v === 'number') return `${v} V`;
		if (Array.isArray(v)) {
			if (!v.length) return null;
			if (v.length === 1 && typeof v[0] === 'object') return `${v[0].voltage} V`;
			return v
				.map((c: any) =>
					typeof c === 'number' ? `${c} V` : `s${c.slot}c${c.channel}=${c.voltage}V`
				)
				.join(', ');
		}
		if (typeof v === 'object') {
			const entries = Object.entries(v);
			if (!entries.length) return null;
			if (entries.length === 1) return `${entries[0][1]} V`;
			return entries.map(([key, value]) => `${key}=${value}V`).join(', ');
		}
		return null;
	}

	function workflowName(run: any): string {
		if (!run?.workflow_id) return 'Manual run';
		return workflows.find((w: any) => w.id === run.workflow_id)?.name ?? `Workflow ${run.workflow_id}`;
	}

	function fmtTime(value: any): string {
		if (!value) return '—';
		const date = new Date(value);
		if (Number.isNaN(date.getTime())) return String(value);
		const pad = (n: number) => String(n).padStart(2, '0');
		return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
	}

	async function fetchExperiment() {
		try {
			const { data } = await api.get(`/experiments/${experimentId}`);
			exp = data;
			telegramChatId = data.telegram_chat_id ?? '';
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to load experiment'));
		}
	}

	async function fetchRuns() {
		const { data } = await api.get(`/experiments/${experimentId}/workflow-runs`);
		runs = data;
		if (selectedRunId === null && selectedRun) selectedRunId = selectedRun.id;
	}

	async function fetchDetectorStatuses() {
		const ids = detectorNames
			.map((name) => allDetectors.find((d: any) => d.name === name)?.id)
			.filter((id: any): id is number => typeof id === 'number');
		if (!ids.length) return;
		const { data } = await api.post('/detectors/status', { detector_ids: ids });
		const next: Record<string, any> = { ...detectorStatus };
		for (const name of detectorNames) {
			const det = allDetectors.find((d: any) => d.name === name);
			const status = det ? data.detectors?.[String(det.id)] : undefined;
			if (status) next[name] = status;
		}
		detectorStatus = next;
	}

	async function pollDashboard() {
		if (pollInFlight || document.hidden) return;
		pollInFlight = true;
		try {
			await fetchRuns();
			await fetchDetectorStatuses();
			pollError = null;
		} catch (err) {
			pollError = formatApiError(err, 'Dashboard refresh failed');
		} finally {
			pollInFlight = false;
		}
		if (followLive) {
			const liveRun = runs.find((r: any) => r.live);
			if (liveRun && selectedRunId !== liveRun.id) selectedRunId = liveRun.id;
		}
		if (
			ws &&
			ws.readyState === WebSocket.OPEN &&
			Date.now() - wsLastMessage > 45000
		) {
			// Half-open socket: no heartbeat for too long, force a reconnect.
			const dead = ws;
			ws = null;
			dead.close();
		}
		if (!ws && runs.some((r: any) => r.live)) connectWs();
	}

	function openRunDetails(run: any) {
		detailRun = run;
	}

	function closeRunDetails() {
		detailRun = null;
	}

	function scheduleWsReconnect() {
		if (destroyed || wsReconnectTimer) return;
		const delay = wsRetryDelay;
		wsRetryDelay = Math.min(wsRetryDelay * 2, 30000);
		wsReconnectTimer = setTimeout(() => {
			wsReconnectTimer = undefined;
			connectWs();
		}, delay);
	}

	function connectWs() {
		if (destroyed) return;
		if (wsReconnectTimer) {
			clearTimeout(wsReconnectTimer);
			wsReconnectTimer = undefined;
		}
		if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
		const token = localStorage.getItem('access_token');
		if (!token) return;
		const wsUrl = `${apiBase().replace(/^http/, 'ws')}/experiments/ws/${experimentId}?token=${encodeURIComponent(token)}`;
		const socket = new WebSocket(wsUrl);
		ws = socket;
		socket.onopen = () => {
			if (ws === socket) {
				wsConnected = true;
				wsRetryDelay = 3000;
				wsLastMessage = Date.now();
			}
		};
		socket.onclose = (event) => {
			if (ws !== socket) return;
			wsConnected = false;
			ws = null;
			// 4404 = no active workflow in the DAQ; idle, not a failure.
			if (event.code !== 4404) scheduleWsReconnect();
		};
		socket.onerror = () => {
			if (ws === socket) wsConnected = false;
		};
		socket.onmessage = (event) => {
			wsLastMessage = Date.now();
			try {
				const msg = JSON.parse(event.data);
				if (msg.type === 'hv_adjustment') {
					lastAdjustment = msg;
				} else if (msg.type === 'experiment_state') {
					for (const wf of msg.workflows ?? []) {
						const run = runs.find((r: any) => r.id === wf.workflow_run_id);
						if (!run) continue;
						if (wf.state) run.effective_status = wf.state;
						run.live = {
							...(run.live ?? {}),
							experiment_state: wf.state,
							task_state: wf.task_state,
							current_task_type: wf.current_task_type
						};
					}
				} else if (msg.type === 'hv_trip' || msg.type === 'trip_alert') {
					tripMessage = msg.message ?? 'HV trip reported';
				} else if (msg.type === 'calibration_proposed') {
					toast.success('Calibration proposal ready for review');
					fetchArtifacts();
				} else if (msg.type === 'disk_warning' || msg.type === 'disk_critical') {
					toast.warning(msg.message ?? 'Disk warning');
				}
			} catch {}
		};
	}

	async function runAction(action: 'pause' | 'resume' | 'stop') {
		const run = selectedRun;
		if (!run) return;
		try {
			await api.post(`/experiments/${experimentId}/workflow-runs/${run.id}/${action}`);
			toast.success(`Run ${action} requested`);
			await fetchRuns();
		} catch (err) {
			toast.error(formatApiError(err, `Failed to ${action} run`));
		}
	}

	// ── Definition tab ────────────────────────────────────────────
	let editorValue = $state('');
	let selectedVersionId = $state<number | null>(null);
	let definitionInitialized = false;
	let preview: any = $state(null);
	let previewError: string | null = $state(null);
	let previewSeq = 0;
	let previewTimer: ReturnType<typeof setTimeout> | undefined;
	let savingDefinition = $state(false);

	function starterTemplate(): string {
		const name = String(exp?.name ?? 'MyExperiment').replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\s*\n\s*/g, ' ');
		return `# LFNP experiment definition - edit and Save to activate.
# Detector names must match detectors on the Detectors page.

exp = Experiment(name="${name}", description="")

# Add a detector (uncomment and set the name):
# exp.add_detector(DetectorRef(name="MyDetector"))
`;
	}

	function insertStarterTemplate() {
		if (editorValue.trim() && !confirm('Replace the editor contents with the starter template?')) return;
		editorValue = starterTemplate();
	}

	function startNewDefinition() {
		selectedVersionId = null;
		editorValue = starterTemplate();
		definitionInitialized = true;
	}

	async function loadVersions() {
		try {
			const { data } = await api.get(`/experiments/${experimentId}/definitions`);
			versions = data;
			if (definitionInitialized) return;
			// Open the tab on the active definition (or the newest one).
			const target = exp?.active_definition_version_id ?? versions[0]?.id;
			if (target) {
				await loadVersion(target);
			} else if (!editorValue.trim()) {
				editorValue = starterTemplate();
			}
			definitionInitialized = true;
		} catch {}
	}

	async function loadVersion(versionId: number) {
		try {
			const { data } = await api.get(`/experiments/${experimentId}/definitions/${versionId}`);
			selectedVersionId = versionId;
			editorValue = data.source_py || JSON.stringify(data.canonical_json, null, 2);
			definitionInitialized = true;
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to load definition version'));
		}
	}

	function prettyValue(value: unknown): string {
		if (value === null || value === undefined) return '∅';
		if (typeof value === 'object') return JSON.stringify(value, null, 2);
		return JSON.stringify(value) ?? String(value);
	}

	function detectorSummary(det: any): string {
		return Object.entries(det.working_values ?? {})
			.map(([label, value]) => `${label}=${value} V`)
			.join(', ');
	}

	function moduleLabel(module: any): string {
		const base =
			typeof module.base_address === 'number'
				? ` @0x${module.base_address.toString(16)}`
				: '';
		return `${module.type ?? 'module'} ${module.name ?? ''}${base}`.trim();
	}

	async function runPreview() {
		const seq = ++previewSeq;
		if (!editorValue.trim()) {
			preview = null;
			previewError = null;
			return;
		}
		try {
			const { data } = await api.post(`/experiments/${experimentId}/definitions/preview`, { source_py: editorValue });
			if (seq !== previewSeq) return;
			preview = data;
			previewError = null;
		} catch (err: any) {
			if (seq !== previewSeq) return;
			preview = null;
			previewError = formatApiError(err, 'Preview failed');
		}
	}

	$effect(() => {
		// Debounced preview whenever the editor content changes.
		void editorValue;
		if (tab !== 'definition') return;
		clearTimeout(previewTimer);
		previewTimer = setTimeout(runPreview, 600);
	});

	async function saveDefinition() {
		savingDefinition = true;
		try {
			const { data } = await api.post(`/experiments/${experimentId}/definitions`, { source_py: editorValue });
			selectedVersionId = data.id;
			toast.success('Definition version saved and activated');
			await loadVersions();
			await fetchExperiment();
			await loadDetectorNames();
			await runPreview();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to save definition'));
		} finally {
			savingDefinition = false;
		}
	}

	async function loadDetectorNames() {
		try {
			const { data } = await api.get('/detectors');
			allDetectors = data;
		} catch {}
		try {
			const { data } = await api.get('/sensor/names');
			allSensors = data;
		} catch {}
		if (exp?.active_definition_version_id) {
			try {
				const { data } = await api.get(`/experiments/${experimentId}/definitions/${exp.active_definition_version_id}`);
				const canonical = data.canonical_json ?? {};
				detectorNames = (canonical.detectors ?? []).map((d: any) => d.name).filter(Boolean);
			} catch {}
		}
	}

	// ── Workflows tab ─────────────────────────────────────────────
	const POLICY_OPTIONS = [
		{ key: 'on_stop', label: 'On stop' },
		{ key: 'on_trip', label: 'On trip' },
		{ key: 'on_fail', label: 'On fail' }
	] as const;
	const POLICY_ACTIONS = [
		{ value: 'standby', label: 'Ramp to standby' },
		{ value: 'off', label: 'Ramp to 0 V and power off' },
		{ value: 'keep', label: 'Keep HV as is' }
	];
	let taskTypes: any[] = $state([]);
	let workflowForm = $state({ name: '' });
	let workflowTasks: any[] = $state([]);
	let workflowPolicy: Record<string, string> = $state({
		on_stop: 'standby',
		on_trip: 'standby',
		on_fail: 'keep'
	});
	let workflowJsonMode = $state(false);
	let workflowJson = $state({ tasks: '', policy: '' });
	let editingWorkflowId: number | null = $state(null);
	let scheduleForm = $state({ workflow_id: 0, name: '', trigger_type: 'interval', trigger_expr: '86400', missed_policy: 'skip', enabled: true });

	async function loadTaskTypes() {
		try {
			taskTypes = (await api.get('/experiments/task-types')).data;
		} catch {}
	}

	function defaultPolicy(): Record<string, string> {
		return { on_stop: 'standby', on_trip: 'standby', on_fail: 'keep' };
	}

	function parseJsonField(text: string, fallback: any) {
		try {
			return JSON.parse(text || 'null') ?? fallback;
		} catch {
			throw new Error('Invalid JSON in form');
		}
	}

	function resetWorkflowForm() {
		editingWorkflowId = null;
		workflowForm = { name: '' };
		workflowTasks = [];
		workflowPolicy = defaultPolicy();
		workflowJsonMode = false;
		workflowJson = { tasks: '', policy: '' };
	}

	function toggleWorkflowJson() {
		if (!workflowJsonMode) {
			workflowJson = {
				tasks: JSON.stringify(workflowTasks, null, 2),
				policy: JSON.stringify(workflowPolicy, null, 2)
			};
			workflowJsonMode = true;
			return;
		}
		try {
			const tasks = JSON.parse(workflowJson.tasks || '[]');
			const policy = JSON.parse(workflowJson.policy || '{}');
			if (!Array.isArray(tasks)) throw new Error('Tasks must be a list');
			workflowTasks = tasks;
			workflowPolicy = { ...defaultPolicy(), ...policy };
			workflowJsonMode = false;
		} catch (err: any) {
			toast.error(`Invalid JSON: ${err.message}`);
		}
	}

	async function fetchWorkflows() {
		try {
			workflows = (await api.get(`/experiments/${experimentId}/workflows`)).data;
		} catch {}
	}

	async function fetchSchedules() {
		try {
			schedules = (await api.get(`/experiments/${experimentId}/schedules`)).data;
		} catch {}
	}

	async function saveWorkflow() {
		let tasks = workflowTasks;
		let trip: Record<string, string> = workflowPolicy;
		if (workflowJsonMode) {
			try {
				tasks = JSON.parse(workflowJson.tasks || '[]');
				trip = { ...defaultPolicy(), ...JSON.parse(workflowJson.policy || '{}') };
				if (!Array.isArray(tasks)) throw new Error('Tasks must be a list');
			} catch (err: any) {
				toast.error(`Invalid JSON: ${err.message}`);
				return;
			}
		}
		try {
			if (editingWorkflowId) {
				await api.put(`/experiments/${experimentId}/workflows/${editingWorkflowId}`, { name: workflowForm.name, tasks_json: tasks, trip_policy_json: trip });
			} else {
				await api.post(`/experiments/${experimentId}/workflows`, { name: workflowForm.name, tasks_json: tasks, trip_policy_json: trip });
			}
			toast.success('Workflow saved');
			resetWorkflowForm();
			await fetchWorkflows();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to save workflow'));
		}
	}

	function editWorkflow(wf: any) {
		editingWorkflowId = wf.id;
		workflowForm = { name: wf.name };
		workflowTasks = wf.tasks_json ?? [];
		workflowPolicy = { ...defaultPolicy(), ...(wf.trip_policy_json ?? {}) };
		workflowJsonMode = false;
	}

	async function deleteWorkflow(wfId: number) {
		try {
			await api.delete(`/experiments/${experimentId}/workflows/${wfId}`);
			await fetchWorkflows();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to delete workflow'));
		}
	}

	async function startWorkflow(wfId: number) {
		try {
			const { data } = await api.post(`/experiments/${experimentId}/workflows/${wfId}/start`);
			toast.success('Workflow started');
			followLive = true;
			selectedRunId = data?.id ?? null;
			tab = 'dashboard';
			await fetchRuns();
			connectWs();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to start workflow'));
		}
	}

	async function createSchedule() {
		try {
			await api.post(`/experiments/${experimentId}/schedules`, scheduleForm);
			toast.success('Schedule created');
			scheduleForm = { ...scheduleForm, name: '', trigger_expr: '86400' };
			await fetchSchedules();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to create schedule'));
		}
	}

	async function deleteSchedule(schedId: number) {
		try {
			await api.delete(`/experiments/${experimentId}/schedules/${schedId}`);
			await fetchSchedules();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to delete schedule'));
		}
	}

	// ── Calibrations & analysis ───────────────────────────────────
	let reviewArtifact: any = $state(null);
	let analysisForm = $state({ script_name: 'iv_knee_finder', files: '', params: '{}' });
	let selectedJob: any = $state(null);
	let jobTimer: ReturnType<typeof setInterval> | undefined;

	async function fetchArtifacts() {
		try {
			artifacts = (await api.get(`/experiments/${experimentId}/calibrations`)).data;
		} catch {}
	}

	async function fetchJobs() {
		try {
			jobs = (await api.get(`/experiments/${experimentId}/analysis-jobs`)).data;
		} catch {}
	}

	async function fetchScripts() {
		try {
			scripts = (await api.get('/experiments/analysis-scripts')).data;
			if (scripts.length && !scripts.find((s: any) => s.name === analysisForm.script_name)) {
				analysisForm.script_name = scripts[0].name;
			}
		} catch {}
	}

	async function reviewCalibration(action: 'apply' | 'reject') {
		if (!reviewArtifact) return;
		try {
			await api.post(`/experiments/${experimentId}/calibrations/${reviewArtifact.id}/${action}`);
			toast.success(`Calibration ${action === 'apply' ? 'applied' : 'rejected'}`);
			reviewArtifact = null;
			await fetchArtifacts();
		} catch (err) {
			toast.error(formatApiError(err, `Failed to ${action} calibration`));
		}
	}

	async function runAnalysisJob() {
		let params: any = {};
		try {
			params = parseJsonField(analysisForm.params, {});
		} catch {
			toast.error('Invalid JSON in analysis params');
			return;
		}
		const files = analysisForm.files.split(',').map((f) => f.trim()).filter(Boolean);
		try {
			const { data } = await api.post(`/experiments/${experimentId}/analysis-jobs`, {
				script_name: analysisForm.script_name,
				params_json: { files, params }
			});
			toast.success('Analysis job started');
			selectedJob = data;
			await fetchJobs();
			startJobPolling();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to start analysis job'));
		}
	}

	function startJobPolling() {
		stopJobPolling();
		jobTimer = setInterval(async () => {
			await fetchJobs();
			if (selectedJob) {
				try {
					selectedJob = (await api.get(`/experiments/${experimentId}/analysis-jobs/${selectedJob.id}`)).data;
				} catch {}
			}
			const active = jobs.some((j: any) => ['pending', 'running'].includes(j.status)) || ['pending', 'running'].includes(selectedJob?.status);
			if (!active) stopJobPolling();
		}, 3000);
	}

	function stopJobPolling() {
		if (jobTimer) clearInterval(jobTimer);
		jobTimer = undefined;
	}

	// ── Members ───────────────────────────────────────────────────
	let memberForm = $state({ user_id: '', role: 'operator', notify_email: true });
	let memberCandidates: any[] = $state([]);

	// ── Telegram (experiment-level group) ─────────────────────────
	let telegramChatId = $state('');
	let savingTelegramChat = $state(false);
	let sendingTelegramTest = $state(false);
	const canEditTelegram = $derived(
		!!$userInfo?.is_superuser ||
			['owner', 'editor'].includes(members.find((m: any) => m.user_id === $userInfo?.id)?.role ?? '')
	);

	async function saveTelegramChat() {
		savingTelegramChat = true;
		try {
			await api.put(`/experiments/${experimentId}/telegram-chat`, { chat_id: telegramChatId.trim() || null });
			toast.success('Telegram chat saved');
			await fetchExperiment();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to save Telegram chat'));
		} finally {
			savingTelegramChat = false;
		}
	}

	async function sendTelegramTest() {
		sendingTelegramTest = true;
		try {
			await api.post(`/experiments/${experimentId}/telegram/test`);
			toast.success('Test Telegram message sent');
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to send test Telegram message'));
		} finally {
			sendingTelegramTest = false;
		}
	}

	async function fetchMembers() {
		try {
			members = (await api.get(`/experiments/${experimentId}/members`)).data;
		} catch {}
	}

	async function fetchMemberCandidates() {
		try {
			memberCandidates = (await api.get(`/experiments/${experimentId}/member-candidates`)).data;
		} catch {
			// Non-owners get 403 here; the UUID field stays available as fallback.
		}
	}

	function memberLabel(member: any) {
		return member.full_name || member.username || member.user_id;
	}

	async function addMember() {
		try {
			await api.post(`/experiments/${experimentId}/members`, {
				user_id: memberForm.user_id,
				role: memberForm.role,
				notify_email: memberForm.notify_email
			});
			toast.success('Member added');
			memberForm = { user_id: '', role: 'operator', notify_email: true };
			await Promise.all([fetchMembers(), fetchMemberCandidates()]);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to add member'));
		}
	}

	async function updateMemberRole(userId: string, role: string, select: HTMLSelectElement) {
		try {
			await api.put(`/experiments/${experimentId}/members/${userId}`, { role });
			await Promise.all([fetchMembers(), fetchMemberCandidates()]);
		} catch (err) {
			select.value = members.find((m: any) => m.user_id === userId)?.role ?? '';
			toast.error(formatApiError(err, 'Failed to update member'));
		}
	}

	async function removeMember(userId: string) {
		try {
			await api.delete(`/experiments/${experimentId}/members/${userId}`);
			await Promise.all([fetchMembers(), fetchMemberCandidates()]);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to remove member'));
		}
	}

	// ── lifecycle ─────────────────────────────────────────────────
	onMount(async () => {
		await fetchExperiment();
		await Promise.all([fetchWorkflows(), fetchSchedules(), fetchArtifacts(), fetchJobs(), fetchScripts(), fetchMembers(), fetchMemberCandidates(), loadDetectorNames(), loadVersions(), loadTaskTypes()]);
		await pollDashboard();
		connectWs();
		pollTimer = setInterval(pollDashboard, 2000);
		loading = false;
	});

	onDestroy(() => {
		destroyed = true;
		if (pollTimer) clearInterval(pollTimer);
		if (wsReconnectTimer) clearTimeout(wsReconnectTimer);
		stopJobPolling();
		ws?.close();
	});

	function adjustmentOffset(): string | null {
		if (!lastAdjustment || lastAdjustment.v_target === undefined || lastAdjustment.v_working === undefined) return null;
		const delta = Number(lastAdjustment.v_target) - Number(lastAdjustment.v_working);
		return `${delta >= 0 ? '+' : ''}${delta.toFixed(1)} V`;
	}

	function resultCharts(job: any): { title: string; labels: any[]; datasets: any[]; chartType: 'line' | 'bar' }[] {
		const result = job?.result_json;
		if (!result || result.error) return [];
		const out: any[] = [];
		const firstChannelWithPoints = (result.channels ?? []).find((c: any) => c.iv_points?.length);
		if (firstChannelWithPoints) {
			out.push({
				title: 'I-V curve',
				labels: firstChannelWithPoints.iv_points.map((p: any) => p.v_mon),
				datasets: [{ label: 'I(V)', data: firstChannelWithPoints.iv_points.map((p: any) => p.i_mon) }],
				chartType: 'line'
			});
		}
		const firstModule = result.modules?.[0];
		if (firstModule?.bins?.length > 1) {
			const labels = firstModule.bins.slice(0, -1).map((b: number, i: number) => (b + firstModule.bins[i + 1]) / 2);
			out.push({ title: `Time spectrum (${firstModule.module})`, labels, datasets: [{ label: 'counts', data: firstModule.counts }], chartType: 'bar' });
		}
		const stabilityChannel = result.channels?.find((c: any) => c.vmon?.v?.length);
		if (stabilityChannel) {
			out.push({
				title: 'VMon over time',
				labels: stabilityChannel.vmon.t_ms,
				datasets: [
					{ label: 'VMon', data: stabilityChannel.vmon.v },
					{ label: 'IMon', data: stabilityChannel.imon.v }
				],
				chartType: 'line'
			});
		}
		return out;
	}
</script>

<svelte:head>
	<title>{exp?.name ?? 'Experiment'} · LFNP DAQ</title>
</svelte:head>

<div class="mx-auto w-full max-w-7xl p-4">
	{#if loading}
		<div class="flex justify-center p-10"><span class="loading loading-spinner loading-lg"></span></div>
	{:else if !exp}
		<div class="alert alert-error">Experiment not found.</div>
	{:else}
		<h1 class="mb-1 text-2xl font-bold">{exp.name}</h1>
		<p class="mb-4 text-sm opacity-70">{exp.description || 'No description'} · definition v{exp.active_definition_version_id ?? 'none'}</p>

		{#if tripMessage}
			<div class="alert alert-error mb-4">
				<AlertTriangle size={18} />
				<span><strong>Trip:</strong> {tripMessage}</span>
				<button class="btn btn-sm" onclick={() => (tripMessage = null)}>Dismiss</button>
			</div>
		{/if}

		<div role="tablist" class="tabs tabs-boxed mb-4">
			{#each [['dashboard', 'Dashboard'], ['definition', 'Definition'], ['workflows', 'Workflows'], ['calibrations', 'Calibrations & Analysis'], ['members', 'Members']] as [id, label]}
				<button role="tab" class="tab" class:tab-active={tab === id} onclick={() => (tab = id as Tab)}>{label}</button>
			{/each}
		</div>

		{#if tab === 'dashboard'}
			<div class="flex flex-col gap-4">
				<div class="card bg-base-200">
					<div class="card-body gap-1">
						<div class="flex flex-wrap items-center gap-2">
							<h2 class="text-lg font-semibold">
								{selectedRun ? `Run #${selectedRun.id}` : 'Workflow run'}
							</h2>
							{#if selectedRun}
								<span class="badge {badge(selectedRun.effective_status)}">{selectedRun.effective_status}</span>
								{#if selectedRun.live?.task_state}<span class="badge badge-outline">{selectedRun.live.task_state}</span>{/if}
								<span class="text-xs opacity-60">{wsConnected ? 'WS connected' : 'WS disconnected'}</span>
							{:else}
								<span class="text-sm opacity-60">No runs yet — start one from the Workflows tab.</span>
							{/if}
						</div>
						{#if selectedRun}
							<p class="text-sm opacity-70">Workflow: <strong>{workflowName(selectedRun)}</strong></p>
							{#if selectedRun.live?.current_task_type}
								<p class="text-sm opacity-70">Current task: <code>{selectedRun.live.current_task_type}</code> (step {(selectedRun.live.current_task_index ?? 0) + 1})</p>
							{/if}
							{@const progress = selectedRun.live?.progress}
							{#if progress}
								{@const percent = progressPercent(progress)}
								<div class="mt-1 flex flex-col gap-1">
									{#if percent !== null}
										<progress class="progress progress-primary w-full" value={percent} max="100"></progress>
									{/if}
									<div class="flex flex-wrap gap-1 text-xs">
										<span class="badge badge-ghost">elapsed {fmtDuration(progress.elapsed_s)}</span>
										{#if progress.remaining_s !== null && progress.remaining_s !== undefined}
											<span class="badge badge-ghost">remaining {fmtDuration(progress.remaining_s)}</span>
										{/if}
										{#if progress.kind === 'scan'}
											{#if progress.scan_type}<span class="badge badge-outline">{progress.scan_type}</span>{/if}
											<span class="badge badge-ghost">point {(progress.point_index ?? 0) + 1}/{progress.points_total || '?'}</span>
											{#if voltageLabel(progress)}<span class="badge badge-ghost">{voltageLabel(progress)}</span>{/if}
											{#if progress.triggers_target}
												<span class="badge badge-ghost">triggers {progress.triggers ?? 0}/{progress.triggers_target}</span>
											{:else if progress.samples_target}
												<span class="badge badge-ghost">samples {progress.samples ?? 0}/{progress.samples_target}</span>
											{/if}
										{:else}
											<span class="badge badge-ghost">{progress.events} events</span>
											<span class="badge badge-ghost">{progress.hv_samples} HV samples</span>
											<span class="badge badge-ghost">{progress.adjustments} adjustments</span>
											<span class="badge badge-ghost">{progress.chunks} chunks</span>
										{/if}
									</div>
								</div>
							{/if}
						{/if}
						{#if lastAdjustment}
							<p class="text-sm">
								Last HV adjustment: <code>{lastAdjustment.detector}</code> ch{lastAdjustment.channel ?? '?'}
								{adjustmentOffset() ? `Δ ${adjustmentOffset()}` : ''}
								{#if lastAdjustment.dry_run}<span class="badge badge-warning badge-sm ml-1">dry-run</span>{/if}
								<span class="badge badge-outline badge-sm ml-1">{lastAdjustment.status}</span>
							</p>
						{/if}
					</div>
				</div>

				<div class="flex flex-wrap items-center gap-2">
					{#if pollError}<span class="text-xs text-error">{pollError}</span>{/if}
					<button class="btn btn-sm btn-warning" onclick={() => runAction('pause')} disabled={!selectedRun?.live}><Pause size={14} /> Pause</button>
					<button class="btn btn-sm btn-success" onclick={() => runAction('resume')} disabled={!selectedRun?.live}><Play size={14} /> Resume</button>
					<button class="btn btn-sm btn-error" onclick={() => runAction('stop')} disabled={!selectedRun?.live}><Square size={14} /> Emergency stop</button>
					<button class="btn btn-sm btn-ghost" onclick={pollDashboard}><RefreshCw size={14} /></button>
					{#if selectedRun}
						<button class="btn btn-sm btn-outline ml-auto" onclick={() => (dashboardDetails = !dashboardDetails)}>
							{dashboardDetails ? 'Hide' : 'Show'} logs &amp; files
						</button>
					{/if}
				</div>

				{#if dashboardDetails && selectedRun}
					{#key selectedRun.id}
						<RunDetails experimentId={experimentId} run={selectedRun} initialTab="log" onclose={() => (dashboardDetails = false)} />
					{/key}
				{/if}

				<div>
					<h2 class="mb-2 text-lg font-semibold">Detectors</h2>
					{#if detectorNames.length === 0}
						<div class="alert">No detectors in the active definition. Save a definition referencing detectors to see live status here.</div>
					{:else}
						<div class="grid gap-3 md:grid-cols-2">
							{#each detectorNames as name (name)}
								{@const status = detectorStatus[name]}
								<div class="card bg-base-200">
									<div class="card-body">
										<div class="flex items-center gap-2">
											<h3 class="font-semibold">{name}</h3>
											<span class="badge {badge(status?.state)}">{status?.state ?? '—'}</span>
										</div>
										{#if status?.channels?.length}
											<table class="table-zebra table table-xs w-full">
												<thead><tr><th>Ch</th><th>VSet</th><th>VMon</th><th>IMon</th><th>State</th></tr></thead>
												<tbody>
													{#each status.channels as ch}
														<tr>
															<td>{ch.label || ch.channel}</td>
															<td>{ch.vset ?? '—'}</td>
															<td>{ch.vmon ?? '—'}</td>
															<td>{fmtNumber(ch.imon)}</td>
															<td><span class="badge badge-xs {channelBadge(ch)}">{channelState(ch)}</span></td>
														</tr>
													{/each}
												</tbody>
											</table>
										{:else}
											<p class="text-sm opacity-60">No live data yet.</p>
										{/if}
									</div>
								</div>
							{/each}
						</div>
					{/if}
				</div>
			</div>

		{:else if tab === 'definition'}
			<div class="flex flex-col gap-4">
				<div class="flex flex-wrap items-center gap-2">
					<select
						class="select select-bordered"
						value={selectedVersionId === null ? '' : String(selectedVersionId)}
						onchange={(e) => {
							const value = (e.target as HTMLSelectElement).value;
							if (!value) startNewDefinition();
							else loadVersion(Number(value));
						}}
					>
						<option value="">New definition…</option>
						{#each versions as v (v.id)}
							<option value={String(v.id)}>v{v.version_number} · {String(v.content_hash).slice(0, 8)}{v.id === exp.active_definition_version_id ? ' (active)' : ''}</option>
						{/each}
					</select>
					<button class="btn btn-outline btn-sm" onclick={insertStarterTemplate}>Starter template</button>
					<button class="btn btn-primary btn-sm" disabled={savingDefinition} onclick={saveDefinition}>
						{#if savingDefinition}<span class="loading loading-spinner loading-sm"></span>{/if} Save &amp; activate
					</button>
					<span class="text-xs opacity-60">Preview runs automatically as you type.</span>
				</div>
				<DefinitionEditor bind:value={editorValue} detectors={allDetectors} sensors={allSensors} />
				{#if previewError}
					<div class="alert alert-error">{previewError}</div>
				{:else if preview}
					<div class="card bg-base-200">
						<div class="card-body">
							<h3 class="font-semibold">Plan preview {preview.changed ? '(changed vs active)' : '(no changes)'}</h3>
							{#if preview.experiment}
								{@const ex = preview.experiment}
								<div class="grid gap-3 md:grid-cols-2">
									<div>
										<h4 class="mb-1 text-sm font-semibold">Detectors</h4>
										{#each ex.detectors ?? [] as det (det.name)}
											<div class="mb-1 rounded bg-base-100 p-2 text-sm">
												<p class="font-medium">{det.name}</p>
												{#if detectorSummary(det)}<p class="opacity-70">working: {detectorSummary(det)}</p>{/if}
												{#if det.correction}
													<p class="opacity-70">
														{det.correction.sensor} · {det.correction.formula}
														· every {det.correction.interval_seconds}s
														· max age {det.correction.max_sensor_age_seconds}s
													</p>
												{/if}
											</div>
										{:else}
											<p class="text-sm opacity-60">None</p>
										{/each}
										<h4 class="mb-1 mt-2 text-sm font-semibold">Digitizers</h4>
										{#each ex.digitizers ?? [] as dig (dig.name ?? dig.link)}
											<p class="text-sm">
												{dig.name ?? ''} ({dig.type === 'DigitizerDT5743' ? 'DT5743' : 'DT5742'}) link {dig.link}
												· {dig.channels?.length ? `${dig.channels.length} channels` : 'all channels'}
												{#if dig.sampling_frequency_ghz}· {dig.sampling_frequency_ghz} GHz{/if}
												{#if dig.fast_trigger}· fast trigger ({dig.fast_trigger_edge}, {dig.fast_trigger_threshold_mv} mV){/if}
											</p>
										{:else}
											<p class="text-sm opacity-60">None</p>
										{/each}
									</div>
									<div>
										<h4 class="mb-1 text-sm font-semibold">VME crates</h4>
										{#each ex.vme_crates ?? [] as crate (crate.link)}
											<p class="text-sm">link {crate.link}:</p>
											<ul class="ml-4 list-disc text-sm opacity-70">
												{#each crate.modules ?? [] as module (module.name)}
													<li>{moduleLabel(module)}</li>
												{:else}
													<li>no modules</li>
												{/each}
											</ul>
										{:else}
											<p class="text-sm opacity-60">None</p>
										{/each}
										<h4 class="mb-1 mt-2 text-sm font-semibold">Readout groups</h4>
										{#each ex.readout_groups ?? [] as group, i (i)}
											<p class="text-sm">
												{group.use_blt ? 'BLT' : 'D32'}
												· {(group.modules ?? []).map(moduleLabel).join(', ') || 'no modules'}
												{#if group.trigger_source}· trigger {group.trigger_source.name}{/if}
												{#if group.max_events}· max {group.max_events} events{/if}
											</p>
										{:else}
											<p class="text-sm opacity-60">None</p>
										{/each}
									</div>
								</div>
							{/if}
							{#if preview.diff?.length}
								<div class="mt-2 flex flex-col gap-2">
									{#each preview.diff as change, i (i)}
										<div class="rounded bg-base-100 p-2">
											<p class="mb-1 font-mono text-xs font-semibold">{change.path}</p>
											<div class="grid gap-1 md:grid-cols-2">
												<pre class="overflow-x-auto whitespace-pre-wrap rounded bg-error/10 p-1 font-mono text-xs text-error">- {prettyValue(change.before)}</pre>
												<pre class="overflow-x-auto whitespace-pre-wrap rounded bg-success/10 p-1 font-mono text-xs text-success">+ {prettyValue(change.after)}</pre>
											</div>
										</div>
									{/each}
								</div>
							{/if}
							<details class="mt-2">
								<summary class="cursor-pointer text-sm">Canonical JSON</summary>
								<pre class="mt-1 max-h-96 overflow-auto rounded bg-base-100 p-2 font-mono text-xs">{JSON.stringify(preview.canonical_json, null, 2)}</pre>
							</details>
						</div>
					</div>
				{/if}
			</div>

		{:else if tab === 'workflows'}
			<div class="flex flex-col gap-6">
				<div>
					<h2 class="mb-2 text-lg font-semibold">Workflows</h2>
					<div class="overflow-x-auto rounded-box border border-base-300 bg-base-100">
						<table class="table-zebra table w-full">
							<thead><tr><th>Name</th><th>Tasks</th><th></th></tr></thead>
							<tbody>
								{#each workflows as wf (wf.id)}
									<tr>
										<td class="font-semibold">{wf.name}</td>
										<td class="font-mono text-xs">{(wf.tasks_json ?? []).map((t: any) => t.type).join(' → ')}</td>
										<td class="whitespace-nowrap">
											<button class="btn btn-xs btn-success" onclick={() => startWorkflow(wf.id)}><Play size={12} /> Start</button>
											<button class="btn btn-xs btn-ghost" onclick={() => editWorkflow(wf)}>Edit</button>
											<button class="btn btn-xs btn-ghost text-error" onclick={() => deleteWorkflow(wf.id)}><Trash2 size={12} /></button>
										</td>
									</tr>
								{:else}
									<tr><td colspan="3" class="opacity-60">No workflows yet.</td></tr>
								{/each}
							</tbody>
						</table>
					</div>
					<div class="card mt-3 bg-base-200">
						<div class="card-body gap-3">
							<h3 class="font-semibold">{editingWorkflowId ? 'Edit workflow' : 'New workflow'}</h3>
							<input class="input input-bordered w-full" placeholder="Workflow name" bind:value={workflowForm.name} />

							<div class="flex items-center justify-between">
								<span class="text-sm font-semibold">Tasks</span>
								<label class="label cursor-pointer justify-end gap-2">
									<span class="label-text text-xs">{workflowJsonMode ? 'JSON editor' : 'Builder'}</span>
									<input type="checkbox" class="toggle toggle-sm" checked={workflowJsonMode} onchange={toggleWorkflowJson} />
								</label>
							</div>
							{#if workflowJsonMode}
								<label class="text-xs opacity-60">Tasks JSON</label>
								<textarea class="textarea textarea-bordered h-40 w-full font-mono text-xs" bind:value={workflowJson.tasks}></textarea>
							{:else}
								<WorkflowBuilder bind:tasks={workflowTasks} {taskTypes} {detectorNames} {detectorChannels} />
							{/if}

							<span class="text-sm font-semibold">HV policy at workflow end</span>
							{#if workflowJsonMode}
								<label class="text-xs opacity-60">Policy JSON</label>
								<textarea class="textarea textarea-bordered h-20 w-full font-mono text-xs" bind:value={workflowJson.policy}></textarea>
							{:else}
								<div class="grid gap-2 md:grid-cols-3">
									{#each POLICY_OPTIONS as option (option.key)}
										<label class="form-control">
											<span class="label-text text-xs">{option.label}</span>
											<select class="select select-bordered select-sm" bind:value={workflowPolicy[option.key]}>
												{#each POLICY_ACTIONS as action (action.value)}
													<option value={action.value}>{action.label}</option>
												{/each}
											</select>
										</label>
									{/each}
								</div>
							{/if}

							<div class="flex gap-2">
								<button class="btn btn-primary btn-sm" onclick={saveWorkflow}>Save workflow</button>
								{#if editingWorkflowId}<button class="btn btn-ghost btn-sm" onclick={resetWorkflowForm}>Cancel edit</button>{/if}
							</div>
						</div>
					</div>
				</div>

				<div>
					<h2 class="mb-2 text-lg font-semibold">Schedules</h2>
					<div class="overflow-x-auto rounded-box border border-base-300 bg-base-100">
						<table class="table-zebra table w-full">
							<thead><tr><th>Name</th><th>Workflow</th><th>Trigger</th><th>Missed</th><th>Next run</th><th></th></tr></thead>
							<tbody>
								{#each schedules as sched (sched.id)}
									<tr>
										<td>{sched.name || '—'}</td>
										<td>{workflows.find((w: any) => w.id === sched.workflow_id)?.name ?? sched.workflow_id}</td>
										<td class="font-mono text-xs">{sched.trigger_type}: {sched.trigger_expr}</td>
										<td>{sched.missed_policy}</td>
										<td>{sched.next_run_at ?? '—'}</td>
										<td><button class="btn btn-xs btn-ghost text-error" onclick={() => deleteSchedule(sched.id)}><Trash2 size={12} /></button></td>
									</tr>
								{:else}
									<tr><td colspan="6" class="opacity-60">No schedules yet.</td></tr>
								{/each}
							</tbody>
						</table>
					</div>
					<div class="card mt-3 bg-base-200">
						<div class="card-body gap-2">
							<h3 class="font-semibold">New schedule</h3>
							<div class="grid gap-2 md:grid-cols-3">
								<select class="select select-bordered" bind:value={scheduleForm.workflow_id}>
									<option value={0} disabled>Workflow…</option>
									{#each workflows as wf (wf.id)}<option value={wf.id}>{wf.name}</option>{/each}
								</select>
								<input class="input input-bordered" placeholder="Name (optional)" bind:value={scheduleForm.name} />
								<select class="select select-bordered" bind:value={scheduleForm.trigger_type}>
									<option value="interval">Interval (seconds)</option>
									<option value="cron">Cron (5 fields)</option>
								</select>
								<input class="input input-bordered font-mono" placeholder={scheduleForm.trigger_type === 'cron' ? '0 3 * * *' : '86400'} bind:value={scheduleForm.trigger_expr} />
								<select class="select select-bordered" bind:value={scheduleForm.missed_policy}>
									<option value="skip">Skip missed</option>
									<option value="run_once_when_free">Run once when free</option>
								</select>
								<label class="label cursor-pointer justify-start gap-2">
									<input type="checkbox" class="toggle toggle-sm" bind:checked={scheduleForm.enabled} /> Enabled
								</label>
							</div>
							<button class="btn btn-primary btn-sm" onclick={createSchedule}><Plus size={14} /> Create schedule</button>
						</div>
					</div>
				</div>

				<div>
					<div class="mb-2 flex items-center gap-2">
						<h2 class="text-lg font-semibold">Runs</h2>
						<select class="select select-bordered select-sm ml-auto" bind:value={runStatusFilter}>
							<option value="all">All statuses</option>
							{#each RUN_STATUSES as status (status)}<option value={status}>{status}</option>{/each}
						</select>
					</div>
					<div class="max-h-96 overflow-auto rounded-box border border-base-300 bg-base-100">
						<table class="table-zebra table w-full">
							<thead class="sticky top-0 z-10 bg-base-100"><tr><th>Run</th><th>Workflow</th><th>Status</th><th>Started</th><th></th></tr></thead>
							<tbody>
								{#each filteredRuns as run (run.id)}
									<tr class="cursor-pointer" class:bg-base-200={selectedRunId === run.id} onclick={() => { selectedRunId = run.id; followLive = false; }}>
										<td>#{run.id}</td>
										<td>{workflows.find((w: any) => w.id === run.workflow_id)?.name ?? run.workflow_id ?? '—'}</td>
										<td><span class="badge {badge(run.effective_status)}">{run.effective_status}</span></td>
										<td>{fmtTime(run.started_at)}</td>
										<td><button class="btn btn-xs btn-ghost" onclick={(e) => { e.stopPropagation(); openRunDetails(run); }}>Files</button></td>
									</tr>
								{:else}
									<tr><td colspan="5" class="opacity-60">No runs yet.</td></tr>
								{/each}
							</tbody>
						</table>
					</div>
					{#if detailRun}
						<div class="mt-3">
							{#key detailRun.id}
								<RunDetails experimentId={experimentId} run={detailRun} onclose={closeRunDetails} />
							{/key}
						</div>
					{/if}
				</div>
			</div>

		{:else if tab === 'calibrations'}
			<div class="flex flex-col gap-6">
				<div>
					<h2 class="mb-2 text-lg font-semibold">Calibration artifacts</h2>
					<div class="overflow-x-auto rounded-box border border-base-300 bg-base-100">
						<table class="table-zebra table w-full">
							<thead><tr><th>ID</th><th>Kind</th><th>Status</th><th>Created</th><th></th></tr></thead>
							<tbody>
								{#each artifacts as artifact (artifact.id)}
									<tr>
										<td>#{artifact.id}</td>
										<td class="font-mono text-xs">{artifact.kind}</td>
										<td><span class="badge {badge(artifact.status)}">{artifact.status}</span></td>
										<td>{artifact.created_at ?? '—'}</td>
										<td><button class="btn btn-xs" onclick={() => (reviewArtifact = artifact)}>Review</button></td>
									</tr>
								{:else}
									<tr><td colspan="5" class="opacity-60">No calibration artifacts yet.</td></tr>
								{/each}
							</tbody>
						</table>
					</div>
				</div>

				<div>
					<h2 class="mb-2 text-lg font-semibold">Analysis</h2>
					<div class="card bg-base-200">
						<div class="card-body gap-2">
							<div class="grid gap-2 md:grid-cols-3">
								<select class="select select-bordered" bind:value={analysisForm.script_name}>
									{#each scripts as script (script.name)}<option value={script.name}>{script.name}</option>{/each}
								</select>
								<input class="input input-bordered font-mono text-xs" placeholder="Files (comma-separated DAQ paths)" bind:value={analysisForm.files} />
								<input class="input input-bordered font-mono text-xs" placeholder="Params JSON" bind:value={analysisForm.params} />
							</div>
							<p class="text-xs opacity-60">{scripts.find((s: any) => s.name === analysisForm.script_name)?.description ?? ''}</p>
							<button class="btn btn-primary btn-sm" onclick={runAnalysisJob}><Play size={14} /> Run analysis</button>
						</div>
					</div>

					<div class="mt-3 overflow-x-auto rounded-box border border-base-300 bg-base-100">
						<table class="table-zebra table w-full">
							<thead><tr><th>Job</th><th>Script</th><th>Status</th><th></th></tr></thead>
							<tbody>
								{#each jobs as job (job.id)}
									<tr class="cursor-pointer" class:bg-base-200={selectedJob?.id === job.id} onclick={() => { selectedJob = job; startJobPolling(); }}>
										<td>#{job.id}</td>
										<td class="font-mono text-xs">{job.script_name}</td>
										<td><span class="badge {badge(job.status)}">{job.status}</span></td>
										<td><button class="btn btn-xs btn-ghost" onclick={() => { selectedJob = job; startJobPolling(); }}>View</button></td>
									</tr>
								{:else}
									<tr><td colspan="4" class="opacity-60">No analysis jobs yet.</td></tr>
								{/each}
							</tbody>
						</table>
					</div>

					{#if selectedJob}
						<div class="card mt-3 bg-base-200">
							<div class="card-body">
								<h3 class="font-semibold">Job #{selectedJob.id} · {selectedJob.script_name} · {selectedJob.status}</h3>
								{#if selectedJob.result_json?.error}
									<div class="alert alert-error">{selectedJob.result_json.error}</div>
								{:else if selectedJob.result_json}
									{#key selectedJob.id + selectedJob.status}
										{#each resultCharts(selectedJob) as chart}
											<ResultChart title={chart.title} labels={chart.labels} datasets={chart.datasets} chartType={chart.chartType} />
										{/each}
									{/key}
									<details class="mt-2">
										<summary class="cursor-pointer text-sm">Raw result JSON</summary>
										<pre class="mt-2 max-h-80 overflow-auto rounded bg-base-100 p-3 text-xs">{JSON.stringify(selectedJob.result_json, null, 2)}</pre>
									</details>
								{:else}
									<p class="text-sm opacity-60">Waiting for the DAQ runner…</p>
								{/if}
							</div>
						</div>
					{/if}
				</div>
			</div>

		{:else if tab === 'members'}
			<div class="flex flex-col gap-4">
				<div class="card bg-base-200">
					<div class="card-body gap-2">
						<h3 class="font-semibold">Telegram alerts</h3>
						<p class="text-sm text-base-content/60">Experiment alerts go to this Telegram group (bot token is set by an admin in Settings). Owners, editors, and admins can change it.</p>
						<div class="flex flex-wrap items-end gap-2">
							<label class="form-control flex flex-col grow">
								<span class="label-text">Telegram chat ID</span>
								<input class="input input-bordered font-mono" placeholder="-1001234567890" bind:value={telegramChatId} disabled={!canEditTelegram} />
							</label>
							<button class="btn btn-outline" onclick={sendTelegramTest} disabled={!canEditTelegram || sendingTelegramTest || !telegramChatId.trim()}>
								{#if sendingTelegramTest}<span class="loading loading-spinner loading-sm"></span>{/if}
								Send test Telegram
							</button>
							<button class="btn btn-primary" onclick={saveTelegramChat} disabled={!canEditTelegram || savingTelegramChat}>
								{#if savingTelegramChat}<span class="loading loading-spinner loading-sm"></span>{/if}
								Save chat ID
							</button>
						</div>
					</div>
				</div>
				<div class="overflow-x-auto rounded-box border border-base-300 bg-base-100">
					<table class="table-zebra table w-full">
						<thead><tr><th>User</th><th>Role</th><th>Notify email</th><th></th></tr></thead>
						<tbody>
							{#each members as member (member.user_id)}
								<tr>
									<td>
										<div class="font-semibold">{memberLabel(member)}</div>
										<div class="text-xs opacity-60">{member.email ?? 'no email'}</div>
										<div class="font-mono text-[10px] opacity-40">{member.user_id}</div>
									</td>
									<td>
										<select class="select select-bordered select-xs" value={member.role} onchange={(e) => updateMemberRole(member.user_id, e.currentTarget.value, e.currentTarget)}>
											<option value="owner">owner</option>
											<option value="editor">editor</option>
											<option value="operator">operator</option>
										</select>
									</td>
									<td>{member.notify_email ? '✓' : '—'}</td>
									<td><button class="btn btn-xs btn-ghost text-error" onclick={() => removeMember(member.user_id)}><Trash2 size={12} /></button></td>
								</tr>
							{:else}
								<tr><td colspan="4" class="opacity-60">No members loaded.</td></tr>
							{/each}
						</tbody>
					</table>
				</div>
				<div class="card bg-base-200">
					<div class="card-body gap-2">
						<h3 class="font-semibold">Add member</h3>
						<div class="grid gap-2 md:grid-cols-3">
							{#if memberCandidates.length}
								<select class="select select-bordered" bind:value={memberForm.user_id}>
									<option value="" disabled>Select user…</option>
									{#each memberCandidates as candidate (candidate.id)}
										<option value={candidate.id}>{candidate.full_name || candidate.username} — {candidate.email}</option>
									{/each}
								</select>
							{:else}
								<input class="input input-bordered font-mono text-xs" placeholder="User UUID (Admin → Users)" bind:value={memberForm.user_id} />
							{/if}
							<select class="select select-bordered" bind:value={memberForm.role}>
								<option value="editor">editor</option>
								<option value="operator">operator</option>
							</select>
							<label class="label cursor-pointer justify-start gap-2"><input type="checkbox" class="toggle toggle-sm" bind:checked={memberForm.notify_email} /> Notify email</label>
						</div>
						<button class="btn btn-primary btn-sm" onclick={addMember}><Plus size={14} /> Add member</button>
					</div>
				</div>
			</div>
		{/if}
	{/if}
</div>

{#if reviewArtifact}
	<div class="modal modal-open">
		<div class="modal-box max-w-3xl">
			<h3 class="text-lg font-bold">Calibration artifact #{reviewArtifact.id} <span class="badge {badge(reviewArtifact.status)} ml-2">{reviewArtifact.status}</span></h3>
			<p class="mt-1 text-sm opacity-70">{reviewArtifact.kind} · created {reviewArtifact.created_at ?? '—'}</p>

			{#if reviewArtifact.proposed_changes_json?.length}
				<table class="table-zebra table mt-3 w-full">
					<thead><tr><th>Channel</th><th>Old working value</th><th>Proposed</th></tr></thead>
					<tbody>
						{#each reviewArtifact.proposed_changes_json as change}
							<tr>
								<td class="font-mono text-xs">{change.channel_label || change.channel_id}</td>
								<td>{change.old_working_value ?? '—'} V</td>
								<td class="font-semibold">{change.new_working_value ?? '—'} V</td>
							</tr>
						{/each}
					</tbody>
				</table>
			{:else}
				<p class="mt-3 text-sm opacity-70">No working-value changes proposed (summary artifact).</p>
			{/if}

			{#if reviewArtifact.metrics_json?.channels?.find((c: any) => c.iv_points?.length)}
				{@const firstIv = reviewArtifact.metrics_json.channels.find((c: any) => c.iv_points?.length)}
				<div class="mt-3">
					<ResultChart
						title="I-V curve"
						labels={firstIv.iv_points.map((p: any) => p.v_mon)}
						datasets={[{ label: 'I(V)', data: firstIv.iv_points.map((p: any) => p.i_mon) }]}
						chartType="line"
					/>
				</div>
			{/if}

			{#if reviewArtifact.metrics_json?.channels?.length}
				<div class="mt-3 max-h-56 overflow-auto">
					<table class="table-zebra table table-xs w-full">
						<thead><tr><th>Channel</th><th>Mean</th><th>RMS</th><th>Knee</th></tr></thead>
						<tbody>
							{#each reviewArtifact.metrics_json.channels.slice(0, 20) as ch}
								<tr>
									<td class="font-mono text-xs">{ch.channel_label || ch.channel || ch.module}</td>
									<td>{ch.mean ?? '—'}</td>
									<td>{ch.rms ?? '—'}</td>
									<td>{ch.knee_voltage ?? '—'}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}

			<div class="modal-action">
				<button class="btn btn-ghost" onclick={() => (reviewArtifact = null)}>Close</button>
				<button class="btn btn-error btn-outline" disabled={reviewArtifact.status !== 'proposed'} onclick={() => reviewCalibration('reject')}>Reject</button>
				<button class="btn btn-success" disabled={reviewArtifact.status !== 'proposed'} onclick={() => reviewCalibration('apply')}>Apply proposal</button>
			</div>
		</div>
	</div>
{/if}
