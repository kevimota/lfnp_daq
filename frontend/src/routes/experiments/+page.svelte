<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { Plus, FlaskConical } from '@lucide/svelte';
	import api from '$lib/api';
	import { toast } from '$lib/toast';
	import { formatApiError } from '$lib/apiError';

	interface Experiment {
		id: number;
		name: string;
		description: string;
		active_definition_version_id: number | null;
	}

	let experiments: Experiment[] = $state([]);
	let runStatus: Record<number, string> = $state({});
	let loading = $state(true);
	let showNewModal = $state(false);
	let creating = $state(false);
	let newExperiment = $state({ name: '', description: '', telegram_chat_id: '' });

	function statusBadge(status: string | undefined) {
		const map: Record<string, string> = {
			running: 'badge-success',
			completed: 'badge-info',
			stopped: 'badge-neutral',
			tripped: 'badge-error',
			failed: 'badge-error',
			paused: 'badge-warning'
		};
		return map[status ?? ''] ?? 'badge-ghost';
	}

	async function fetchExperiments() {
		loading = true;
		try {
			const { data } = await api.get('/experiments');
			experiments = data;
			await Promise.all(
				experiments.map(async (exp) => {
					try {
						const { data: runs } = await api.get(`/experiments/${exp.id}/workflow-runs`);
						const latest = runs?.find((r: any) => r.live) ?? runs?.[0];
						runStatus[exp.id] = latest?.effective_status ?? 'idle';
					} catch {
						runStatus[exp.id] = 'idle';
					}
				})
			);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to load experiments'));
		} finally {
			loading = false;
		}
	}

	async function createExperiment() {
		if (!newExperiment.name.trim()) return;
		creating = true;
		try {
			const { data } = await api.post('/experiments', {
				name: newExperiment.name,
				description: newExperiment.description,
				telegram_chat_id: newExperiment.telegram_chat_id.trim() || null
			});
			toast.success('Experiment created');
			showNewModal = false;
			newExperiment = { name: '', description: '', telegram_chat_id: '' };
			await goto(`/experiments/${data.id}`);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to create experiment'));
		} finally {
			creating = false;
		}
	}

	onMount(fetchExperiments);
</script>

<svelte:head>
	<title>Experiments · LFNP DAQ</title>
</svelte:head>

<div class="mx-auto w-full max-w-6xl p-4">
	<div class="mb-4 flex items-center justify-between">
		<h1 class="flex items-center gap-2 text-2xl font-bold"><FlaskConical /> Experiments</h1>
		<button class="btn btn-primary" onclick={() => (showNewModal = true)}>
			<Plus size={18} /> New Experiment
		</button>
	</div>

	{#if loading}
		<div class="flex justify-center p-10"><span class="loading loading-spinner loading-lg"></span></div>
	{:else if experiments.length === 0}
		<div class="alert">No experiments yet. Create one to get started.</div>
	{:else}
		<div class="overflow-x-auto rounded-box border border-base-300 bg-base-100">
			<table class="table-zebra table w-full">
				<thead>
					<tr><th>Name</th><th>Description</th><th>Active definition</th><th>Workflow status</th><th></th></tr>
				</thead>
				<tbody>
					{#each experiments as exp (exp.id)}
						<tr>
							<td class="font-semibold">{exp.name}</td>
							<td>{exp.description || '—'}</td>
							<td>{exp.active_definition_version_id ? `v${exp.active_definition_version_id}` : '—'}</td>
							<td><span class="badge {statusBadge(runStatus[exp.id])}">{runStatus[exp.id] ?? 'idle'}</span></td>
							<td><a class="btn btn-sm btn-ghost" href="/experiments/{exp.id}">Open</a></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>

{#if showNewModal}
	<div class="modal modal-open">
		<div class="modal-box">
			<h3 class="text-lg font-bold">New Experiment</h3>
			<div class="mt-4 flex flex-col gap-3">
				<label class="form-control">
					<span class="label-text mb-1">Name</span>
					<input class="input input-bordered w-full" bind:value={newExperiment.name} placeholder="Muon Decay &amp; TOF" />
				</label>
				<label class="form-control">
					<span class="label-text mb-1">Description</span>
					<textarea class="textarea textarea-bordered w-full" bind:value={newExperiment.description}></textarea>
				</label>
				<label class="form-control">
					<span class="label-text mb-1">Telegram chat ID (optional)</span>
					<input class="input input-bordered w-full font-mono" bind:value={newExperiment.telegram_chat_id} placeholder="-1001234567890" />
					<span class="text-xs text-base-content/60 mt-1">Group that receives this experiment's alerts. The bot token is set by an admin in Settings.</span>
				</label>
			</div>
			<div class="modal-action">
				<button class="btn btn-ghost" onclick={() => (showNewModal = false)}>Cancel</button>
				<button class="btn btn-primary" disabled={creating || !newExperiment.name.trim()} onclick={createExperiment}>
					{#if creating}<span class="loading loading-spinner loading-sm"></span>{/if} Create
				</button>
			</div>
		</div>
	</div>
{/if}
