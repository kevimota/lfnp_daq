<script lang="ts">
	import { onMount, onDestroy } from 'svelte';
	import { page } from '$app/state';
	import { ArrowLeft, Plus, Pencil, Trash2, AlertTriangle } from '@lucide/svelte';
	import api from '$lib/api';
	import { toast } from '$lib/toast';
	import { formatApiError } from '$lib/apiError';

	const detectorId = $derived(Number(page.params.id));

	interface Channel {
		id: number;
		detector_id: number;
		power_supply_id: number;
		slot: number;
		channel: number;
		kind: string;
		label: string;
		standby_value: number;
		working_value: number;
		unit: string;
		iset_value: number | null;
		rup_value: number | null;
		rdwn_value: number | null;
		is_orphaned: boolean;
	}

	interface Detector {
		id: number;
		name: string;
		description: string;
		notes: string;
		channels: Channel[];
	}

	interface LiveChannel extends Channel {
		vset: number | null;
		vmon: number | null;
		iset: number | null;
		imon: number | null;
		is_on: boolean | null;
		ramping: boolean | null;
		tripped: boolean | null;
		error: string | null;
	}

	interface DetectorStatus {
		detector_id: number;
		state: string;
		error: string | null;
		channels: LiveChannel[];
	}

	let detector = $state<Detector | null>(null);
	let supplies = $state<{ id: number; name: string }[]>([]);
	let status = $state<DetectorStatus | null>(null);
	let tab = $state<'configure' | 'control'>('configure');
	let loading = $state(true);

	let editingMeta = $state(false);
	let meta = $state({ name: '', description: '', notes: '' });
	let savingMeta = $state(false);

	let showChannelModal = $state(false);
	let savingChannel = $state(false);
	let channelForm = $state({
		id: null as number | null,
		power_supply_id: 0,
		slot: 0,
		channel: 0,
		kind: 'hv',
		label: '',
		standby_value: 0,
		working_value: 0,
		unit: 'V',
		iset_value: null as number | null,
		rup_value: null as number | null,
		rdwn_value: null as number | null
	});

	let confirmAction = $state<'standby' | 'on' | 'off' | null>(null);

	let statusTimer: ReturnType<typeof setInterval> | undefined;

	function stateBadge(state: string | undefined) {
		const map: Record<string, string> = {
			on: 'badge-success',
			standby: 'badge-info',
			off: 'badge-neutral',
			ramping: 'badge-warning',
			trip: 'badge-error',
			error: 'badge-error',
			undefined: 'badge-ghost'
		};
		return map[state ?? 'undefined'] ?? 'badge-ghost';
	}

	function channelBadge(channel: LiveChannel) {
		if (channel.error || channel.tripped) return 'badge-error';
		if (channel.ramping) return 'badge-warning';
		if (channel.is_on) return 'badge-success';
		return 'badge-neutral';
	}

	function channelState(channel: LiveChannel) {
		if (channel.error) return 'error';
		if (channel.tripped) return 'tripped';
		if (channel.ramping) return 'ramping';
		return channel.is_on ? 'on' : 'off';
	}

	function num(value: number | null | undefined) {
		return value === null || value === undefined ? '—' : Number(value).toFixed(2);
	}

	async function fetchDetector() {
		try {
			const { data } = await api.get(`/detectors/${detectorId}`);
			detector = data;
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to load detector'));
		}
	}

	async function fetchSupplies() {
		try {
			const { data } = await api.get('/hardware/caen-ps');
			supplies = data;
		} catch {
			// The channel picker simply stays empty if hardware cannot be loaded.
		}
	}

	async function fetchStatus() {
		try {
			const { data } = await api.get(`/detectors/${detectorId}/status`);
			status = data;
		} catch {
			// Status polling failures are shown in the table via the last response.
		}
	}

	onMount(async () => {
		await Promise.all([fetchDetector(), fetchSupplies(), fetchStatus()]);
		loading = false;
		statusTimer = setInterval(fetchStatus, 3000);
	});

	onDestroy(() => {
		if (statusTimer) clearInterval(statusTimer);
	});

	function openMetaEdit() {
		if (!detector) return;
		meta = { name: detector.name, description: detector.description, notes: detector.notes };
		editingMeta = true;
	}

	async function saveMeta() {
		savingMeta = true;
		try {
			await api.put(`/detectors/${detectorId}`, meta);
			editingMeta = false;
			await fetchDetector();
			toast.success('Detector updated');
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to update detector'));
		} finally {
			savingMeta = false;
		}
	}

	function openAddChannel() {
		channelForm = {
			id: null,
			power_supply_id: supplies[0]?.id ?? 0,
			slot: 0,
			channel: 0,
			kind: 'hv',
			label: '',
			standby_value: 0,
			working_value: 0,
			unit: 'V',
			iset_value: null,
			rup_value: null,
			rdwn_value: null
		};
		showChannelModal = true;
	}

	function openEditChannel(channel: Channel) {
		channelForm = {
			id: channel.id,
			power_supply_id: channel.power_supply_id,
			slot: channel.slot,
			channel: channel.channel,
			kind: channel.kind,
			label: channel.label,
			standby_value: channel.standby_value,
			working_value: channel.working_value,
			unit: channel.unit,
			iset_value: channel.iset_value,
			rup_value: channel.rup_value,
			rdwn_value: channel.rdwn_value
		};
		showChannelModal = true;
	}

	async function saveChannel() {
		savingChannel = true;
		const payload = {
			power_supply_id: channelForm.power_supply_id,
			slot: channelForm.slot,
			channel: channelForm.channel,
			kind: channelForm.kind,
			label: channelForm.label,
			standby_value: channelForm.standby_value,
			working_value: channelForm.working_value,
			unit: channelForm.unit,
			iset_value: channelForm.iset_value,
			rup_value: channelForm.rup_value,
			rdwn_value: channelForm.rdwn_value
		};
		try {
			if (channelForm.id === null) {
				await api.post(`/detectors/${detectorId}/channels`, payload);
			} else {
				await api.put(`/detectors/${detectorId}/channels/${channelForm.id}`, payload);
			}
			showChannelModal = false;
			await Promise.all([fetchDetector(), fetchStatus()]);
			toast.success('Channel saved');
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to save channel'));
		} finally {
			savingChannel = false;
		}
	}

	async function deleteChannel(channel: Channel) {
		if (!confirm(`Remove "${channel.label || 'channel'}" from this detector?`)) return;
		try {
			await api.delete(`/detectors/${detectorId}/channels/${channel.id}`);
			await Promise.all([fetchDetector(), fetchStatus()]);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to remove channel'));
		}
	}

	function targetFor(channel: Channel) {
		if (confirmAction === 'off') return 0;
		if (confirmAction === 'standby') return channel.standby_value;
		return channel.working_value;
	}

	async function runAction() {
		if (!confirmAction) return;
		const action = confirmAction;
		// Close the dialog right away: the command keeps running in the
		// background and the 3 s status poll shows the ramp.
		confirmAction = null;
		const request =
			action === 'off'
				? api.post(`/detectors/${detectorId}/off`)
				: api.post(`/detectors/${detectorId}/apply`, { state: action });
		try {
			const { data } = await request;
			if (data.success === false) {
				toast.error(data.error || 'Some channels did not reach the target');
			} else {
				toast.success(action === 'off' ? 'Detector switched off' : `Detector sent to ${action}`);
			}
		} catch (err) {
			toast.error(formatApiError(err, 'Action failed'));
		} finally {
			await fetchStatus();
		}
	}

	const actionTitle = $derived(
		confirmAction === 'off'
			? 'Switch off detector'
			: confirmAction === 'standby'
				? 'Go to Standby'
				: 'Go to ON'
	);
</script>

<div class="my-2 mb-4 flex items-center justify-between gap-3">
	<div class="flex items-center gap-3">
		<a class="btn btn-ghost btn-sm" href="/detectors"><ArrowLeft class="size-4" /></a>
		<h1 class="bg-neutral p-2 text-3xl uppercase">
			<strong>{detector?.name ?? 'detector'}</strong>
		</h1>
		{#if status}
			<span class="badge badge-lg {stateBadge(status.state)}">{status.state}</span>
		{/if}
	</div>
</div>

{#if loading}
	<div class="my-8 flex items-center gap-3">
		<span class="loading loading-spinner"></span>
		<span class="text-base-content/60">Loading detector...</span>
	</div>
{:else if !detector}
	<div class="alert alert-error">Detector not found.</div>
{:else}
	<div role="tablist" class="tabs tabs-box mb-4">
		<button
			role="tab"
			class="tab"
			class:tab-active={tab === 'configure'}
			onclick={() => (tab = 'configure')}
		>
			Configure
		</button>
		<button
			role="tab"
			class="tab"
			class:tab-active={tab === 'control'}
			onclick={() => (tab = 'control')}
		>
			Control
		</button>
	</div>

	{#if tab === 'configure'}
		<div class="card bg-base-200">
			<div class="card-body">
				<div class="flex items-center justify-between">
					<h2 class="card-title text-xl">Detector</h2>
					<button class="btn btn-ghost btn-sm" onclick={openMetaEdit}>
						<Pencil class="size-4" /> Edit
					</button>
				</div>
				<dl class="grid grid-cols-1 gap-4 md:grid-cols-3">
					<div>
						<dt class="text-base-content/60 text-sm">Name</dt>
						<dd class="font-semibold">{detector.name}</dd>
					</div>
					<div>
						<dt class="text-base-content/60 text-sm">Description</dt>
						<dd>{detector.description || '—'}</dd>
					</div>
					<div>
						<dt class="text-base-content/60 text-sm">Notes</dt>
						<dd class="whitespace-pre-wrap">{detector.notes || '—'}</dd>
					</div>
				</dl>
			</div>
		</div>

		<div class="card bg-base-200 mt-6">
			<div class="card-body">
				<div class="flex items-center justify-between">
					<h2 class="card-title text-xl">Channels</h2>
					<button
						class="btn btn-primary btn-sm"
						onclick={openAddChannel}
						disabled={!supplies.length}
					>
						<Plus class="size-4" /> Add Channel
					</button>
				</div>

				{#if !supplies.length}
					<p class="text-warning text-sm">
						No power supplies registered. Add one on the <a class="link" href="/hardware"
							>Hardware</a
						> page first.
					</p>
				{/if}

				<div class="overflow-x-auto">
					<table class="table">
						<thead>
							<tr>
								<th>Label</th>
								<th>Kind</th>
								<th>Power supply</th>
								<th>Slot / Ch</th>
								<th>Standby</th>
								<th>ON</th>
								<th>Unit</th>
								<th></th>
							</tr>
						</thead>
						<tbody>
							{#each detector.channels as channel (channel.id)}
								<tr class:opacity-50={channel.is_orphaned}>
									<td>
										{channel.label || '—'}
										{#if channel.is_orphaned}
											<span class="badge badge-error badge-sm ml-1">orphaned</span>
										{/if}
									</td>
									<td><span class="badge badge-outline">{channel.kind.toUpperCase()}</span></td>
									<td
										>{supplies.find((s) => s.id === channel.power_supply_id)?.name ??
											`#${channel.power_supply_id}`}</td
									>
									<td>{channel.slot} / {channel.channel}</td>
									<td>{channel.standby_value}</td>
									<td>{channel.working_value}</td>
									<td>{channel.unit}</td>
									<td class="flex gap-1">
										<button class="btn btn-ghost btn-sm" onclick={() => openEditChannel(channel)}>
											<Pencil class="size-4" />
										</button>
										<button
											class="btn btn-ghost btn-sm text-error"
											onclick={() => deleteChannel(channel)}
										>
											<Trash2 class="size-4" />
										</button>
									</td>
								</tr>
							{:else}
								<tr>
									<td colspan="8" class="text-center py-8 text-base-content/50">
										No channels attached. Add one to control this detector.
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</div>
		</div>
	{:else}
		<div class="card bg-base-200">
			<div class="card-body">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<div class="flex items-center gap-2">
						<h2 class="card-title text-xl">Live channels</h2>
						{#if status}
							<span class="badge {stateBadge(status.state)}">{status.state}</span>
						{/if}
					</div>
					<div class="flex gap-2">
						<button class="btn btn-neutral btn-sm" onclick={() => (confirmAction = 'standby')}>
							Go to Standby
						</button>
						<button class="btn btn-success btn-sm" onclick={() => (confirmAction = 'on')}>
							Go to ON
						</button>
						<button class="btn btn-error btn-sm" onclick={() => (confirmAction = 'off')}>
							Power Off
						</button>
					</div>
				</div>

				{#if status?.error}
					<div class="alert alert-warning mt-3">
						<AlertTriangle class="size-4" />
						{status.error}
					</div>
				{/if}

				<div class="mt-2 overflow-x-auto">
					<table class="table-sm table">
						<thead>
							<tr>
								<th>Label</th>
								<th>Kind</th>
								<th>Slot / Ch</th>
								<th>VSet</th>
								<th>VMon</th>
								<th>ISet</th>
								<th>IMon</th>
								<th>Pw</th>
								<th>Status</th>
							</tr>
						</thead>
						<tbody>
							{#each status?.channels ?? [] as channel (channel.id)}
								<tr class:opacity-50={channel.is_orphaned}>
									<td>{channel.label || '—'}</td>
									<td>{channel.kind.toUpperCase()}</td>
									<td>{channel.slot} / {channel.channel}</td>
									<td>{num(channel.vset)}</td>
									<td>{num(channel.vmon)}</td>
									<td>{num(channel.iset)}</td>
									<td>{num(channel.imon)}</td>
									<td>{channel.is_on === null ? '—' : channel.is_on ? 'On' : 'Off'}</td>
									<td>
										<span class="badge badge-sm {channelBadge(channel)}"
											>{channelState(channel)}</span
										>
									</td>
								</tr>
							{:else}
								<tr>
									<td colspan="9" class="text-center py-8 text-base-content/50">
										{status ? 'No channels attached.' : 'Loading status...'}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<p class="text-base-content/50 text-xs">
					Live values poll every 3 seconds. Applying a state blocks until the channels finish
					ramping or the DAQ reports a timeout.
				</p>
			</div>
		</div>
	{/if}
{/if}

{#if editingMeta && detector}
	<div class="modal modal-open">
		<div class="modal-box max-w-xl">
			<h3 class="mb-4 text-2xl font-bold">Edit Detector</h3>
			<div class="flex flex-col gap-4">
				<label class="form-control flex flex-col">
					<span class="label-text">Name</span>
					<input type="text" class="input input-bordered" bind:value={meta.name} />
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Description</span>
					<input type="text" class="input input-bordered" bind:value={meta.description} />
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Notes</span>
					<textarea class="textarea textarea-bordered" bind:value={meta.notes}></textarea>
				</label>
			</div>
			<div class="modal-action">
				<button class="btn" onclick={() => (editingMeta = false)}>Cancel</button>
				<button class="btn btn-primary" onclick={saveMeta} disabled={savingMeta || !meta.name}>
					{savingMeta ? 'Saving...' : 'Save'}
				</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={() => (editingMeta = false)}></div>
	</div>
{/if}

{#if showChannelModal}
	<div class="modal modal-open">
		<div class="modal-box max-w-xl">
			<h3 class="mb-4 text-2xl font-bold">
				{channelForm.id === null ? 'Add Channel' : 'Edit Channel'}
			</h3>
			<div class="flex flex-col gap-4">
				<label class="form-control flex flex-col">
					<span class="label-text">Power supply</span>
					<select class="select select-bordered" bind:value={channelForm.power_supply_id}>
						{#each supplies as supply (supply.id)}
							<option value={supply.id}>{supply.name}</option>
						{/each}
					</select>
				</label>
				<div class="grid grid-cols-2 gap-4">
					<label class="form-control flex flex-col">
						<span class="label-text">Slot</span>
						<input
							type="number"
							min="0"
							class="input input-bordered"
							bind:value={channelForm.slot}
						/>
					</label>
					<label class="form-control flex flex-col">
						<span class="label-text">Channel</span>
						<input
							type="number"
							min="0"
							class="input input-bordered"
							bind:value={channelForm.channel}
						/>
					</label>
				</div>
				<div class="grid grid-cols-2 gap-4">
					<label class="form-control flex flex-col">
						<span class="label-text">Kind</span>
						<select class="select select-bordered" bind:value={channelForm.kind}>
							<option value="hv">HV</option>
							<option value="lv">LV</option>
						</select>
					</label>
					<label class="form-control flex flex-col">
						<span class="label-text">Unit</span>
						<input type="text" class="input input-bordered" bind:value={channelForm.unit} />
					</label>
				</div>
				<label class="form-control flex flex-col">
					<span class="label-text">Label</span>
					<input
						type="text"
						class="input input-bordered"
						bind:value={channelForm.label}
						placeholder="e.g. Drift, GEM top, FEU 1"
					/>
				</label>
				<div class="grid grid-cols-2 gap-4">
					<label class="form-control flex flex-col">
						<span class="label-text">Standby value</span>
						<input
							type="number"
							step="0.1"
							min="0"
							class="input input-bordered"
							bind:value={channelForm.standby_value}
						/>
					</label>
					<label class="form-control flex flex-col">
						<span class="label-text">ON value</span>
						<input
							type="number"
							step="0.1"
							min="0"
							class="input input-bordered"
							bind:value={channelForm.working_value}
						/>
					</label>
				</div>
				<p class="text-base-content/50 text-xs">
					Saving only stores the values. It does not change the hardware. Setpoints are checked
					against the channel's SVMax.
				</p>
				<details class="collapse-arrow border-base-300 collapse border">
					<summary class="collapse-title font-semibold">Advanced (optional)</summary>
					<div class="collapse-content grid grid-cols-3 gap-4">
						<label class="form-control flex flex-col">
							<span class="label-text">I0Set trip current</span>
							<input
								type="number"
								step="0.1"
								min="0"
								class="input input-bordered"
								bind:value={channelForm.iset_value}
								placeholder="leave empty to keep"
							/>
						</label>
						<label class="form-control flex flex-col">
							<span class="label-text">Ramp up (RUp)</span>
							<input
								type="number"
								step="0.1"
								min="0"
								class="input input-bordered"
								bind:value={channelForm.rup_value}
								placeholder="leave empty to keep"
							/>
						</label>
						<label class="form-control flex flex-col">
							<span class="label-text">Ramp down (RDWn)</span>
							<input
								type="number"
								step="0.1"
								min="0"
								class="input input-bordered"
								bind:value={channelForm.rdwn_value}
								placeholder="leave empty to keep"
							/>
						</label>
						<p class="text-base-content/50 col-span-3 text-xs">
							These are written to the hardware on every apply. Empty means "leave the hardware
							value unchanged".
						</p>
					</div>
				</details>
			</div>
			<div class="modal-action">
				<button class="btn" onclick={() => (showChannelModal = false)}>Cancel</button>
				<button class="btn btn-primary" onclick={saveChannel} disabled={savingChannel}>
					{savingChannel ? 'Saving...' : 'Save'}
				</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={() => (showChannelModal = false)}></div>
	</div>
{/if}

{#if confirmAction && detector}
	<div class="modal modal-open">
		<div class="modal-box max-h-[85vh] max-w-2xl overflow-y-auto">
			<h3 class="mb-2 text-2xl font-bold">{actionTitle}</h3>
			<p class="text-base-content/60 mb-4 text-sm">
				These channels will change. High voltage ordering is applied by the DAQ (LV first when going
				to ON, HV first when going to Standby or Off).
			</p>
			<div class="overflow-x-auto">
				<table class="table-sm table">
					<thead>
						<tr>
							<th>Label</th>
							<th>Kind</th>
							<th>Slot / Ch</th>
							<th>Current</th>
							<th>Target</th>
						</tr>
					</thead>
					<tbody>
						{#each detector.channels.filter((c) => !c.is_orphaned) as channel (channel.id)}
							<tr>
								<td>{channel.label || '—'}</td>
								<td>{channel.kind.toUpperCase()}</td>
								<td>{channel.slot} / {channel.channel}</td>
								<td>
									{num(status?.channels.find((c) => c.id === channel.id)?.vmon)}
									{channel.unit}
								</td>
								<td class="font-semibold">{targetFor(channel)} {channel.unit}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			<p class="text-warning mt-3 text-xs">This changes the physical power-supply outputs.</p>
			<div class="modal-action">
				<button class="btn" onclick={() => (confirmAction = null)}>Cancel</button>
				<button
					class="btn {confirmAction === 'off' ? 'btn-error' : 'btn-primary'}"
					onclick={runAction}
				>
					Confirm
				</button>
			</div>
		</div>
		<div
			class="modal-backdrop"
			onclick={() => {
				confirmAction = null;
			}}
		></div>
	</div>
{/if}
