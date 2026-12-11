<script lang="ts">
	import { onMount } from 'svelte';
	import { Plus, Pencil, Trash2 } from '@lucide/svelte';
	import api from '$lib/api';
	import { toast } from '$lib/toast';
	import { formatApiError } from '$lib/apiError';

	interface DetectorChannel {
		id: number;
		label: string;
		kind: string;
	}

	interface Detector {
		id: number;
		name: string;
		description: string;
		notes: string;
		channels: DetectorChannel[];
	}

	let detectors: Detector[] = $state([]);
	let states: Record<number, string> = $state({});
	let loading = $state(true);

	let showNewModal = $state(false);
	let creating = $state(false);
	let newDetector = $state({ name: '', description: '', notes: '' });

	let editDetector = $state<Detector | null>(null);
	let updating = $state(false);

	function stateBadge(state: string | undefined) {
		const map: Record<string, string> = {
			on: 'badge-success',
			standby: 'badge-neutral',
			off: 'badge-neutral',
			ramping: 'badge-info',
			trip: 'badge-error',
			error: 'badge-error',
			undefined: 'badge-warning'
		};
		return map[state ?? 'undefined'] ?? 'badge-ghost';
	}

	async function fetchDetectors() {
		loading = true;
		try {
			const { data } = await api.get('/detectors');
			detectors = data;
			await Promise.all(
				detectors.map(async (d) => {
					try {
						const { data: status } = await api.get(`/detectors/${d.id}/status`);
						states[d.id] = status.state;
					} catch {
						states[d.id] = 'undefined';
					}
				})
			);
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to load detectors'));
		} finally {
			loading = false;
		}
	}

	async function createDetector() {
		creating = true;
		try {
			await api.post('/detectors', newDetector);
			showNewModal = false;
			newDetector = { name: '', description: '', notes: '' };
			await fetchDetectors();
			toast.success('Detector created');
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to create detector'));
		} finally {
			creating = false;
		}
	}

	function openEdit(detector: Detector) {
		editDetector = { ...detector };
	}

	async function updateDetector() {
		if (!editDetector) return;
		updating = true;
		try {
			await api.put(`/detectors/${editDetector.id}`, {
				name: editDetector.name,
				description: editDetector.description,
				notes: editDetector.notes
			});
			editDetector = null;
			await fetchDetectors();
			toast.success('Detector updated');
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to update detector'));
		} finally {
			updating = false;
		}
	}

	async function deleteDetector(detector: Detector) {
		if (!confirm(`Delete detector "${detector.name}" and all its channels?`)) return;
		try {
			await api.delete(`/detectors/${detector.id}`);
			toast.success(`Detector "${detector.name}" deleted`);
			await fetchDetectors();
		} catch (err) {
			toast.error(formatApiError(err, 'Failed to delete detector'));
		}
	}

	onMount(fetchDetectors);
</script>

<div class="my-2 mb-4 flex items-center justify-between">
	<div class="flex items-center justify-between">
		<h1 class="bg-neutral p-2 text-4xl uppercase"><strong>detectors</strong></h1>
	</div>
</div>

<div class="card bg-base-200">
	<div class="card-body">
		<div class="flex items-center justify-between">
			<h2 class="card-title text-xl">Detectors</h2>
			<button class="btn btn-primary btn-sm" onclick={() => (showNewModal = true)}>
				<Plus class="size-4" /> New Detector
			</button>
		</div>

		<div class="overflow-x-auto">
			<table class="table">
				<thead>
					<tr>
						<th>Name</th>
						<th>Description</th>
						<th>Channels</th>
						<th>State</th>
						<th></th>
					</tr>
				</thead>
				<tbody>
					{#each detectors as detector (detector.id)}
						<tr>
							<td>
								<a class="link link-hover font-semibold" href={`/detectors/${detector.id}`}>
									{detector.name}
								</a>
							</td>
							<td class="max-w-60 truncate">{detector.description}</td>
							<td>{detector.channels.length}</td>
							<td>
								<span class="badge {stateBadge(states[detector.id])}">
									{states[detector.id] ?? 'undefined'}
								</span>
							</td>
							<td class="flex gap-1">
								<a class="btn btn-ghost btn-sm" href={`/detectors/${detector.id}`}>Open</a>
								<button class="btn btn-ghost btn-sm" onclick={() => openEdit(detector)}>
									<Pencil class="size-4" />
								</button>
								<button
									class="btn btn-ghost btn-sm text-error"
									onclick={() => deleteDetector(detector)}
								>
									<Trash2 class="size-4" />
								</button>
							</td>
						</tr>
					{:else}
						<tr>
							<td colspan="5" class="text-center py-8 text-base-content/50">
								{loading ? 'Loading detectors...' : 'No detectors configured.'}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</div>
</div>

{#if showNewModal}
	<div class="modal modal-open">
		<div class="modal-box max-w-xl">
			<h3 class="mb-4 text-2xl font-bold">New Detector</h3>
			<div class="flex flex-col gap-4">
				<label class="form-control flex flex-col">
					<span class="label-text">Name</span>
					<input
						type="text"
						class="input input-bordered"
						bind:value={newDetector.name}
						placeholder="e.g. GEM stack"
					/>
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Description</span>
					<input type="text" class="input input-bordered" bind:value={newDetector.description} />
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Notes</span>
					<textarea class="textarea textarea-bordered" bind:value={newDetector.notes}></textarea>
				</label>
			</div>
			<div class="modal-action">
				<button class="btn" onclick={() => (showNewModal = false)}>Cancel</button>
				<button
					class="btn btn-primary"
					onclick={createDetector}
					disabled={creating || !newDetector.name}
				>
					{creating ? 'Creating...' : 'Create'}
				</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={() => (showNewModal = false)}></div>
	</div>
{/if}

{#if editDetector}
	<div class="modal modal-open">
		<div class="modal-box max-w-xl">
			<h3 class="mb-4 text-2xl font-bold">Edit Detector</h3>
			<div class="flex flex-col gap-4">
				<label class="form-control flex flex-col">
					<span class="label-text">Name</span>
					<input type="text" class="input input-bordered" bind:value={editDetector.name} />
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Description</span>
					<input type="text" class="input input-bordered" bind:value={editDetector.description} />
				</label>
				<label class="form-control flex flex-col">
					<span class="label-text">Notes</span>
					<textarea class="textarea textarea-bordered" bind:value={editDetector.notes}></textarea>
				</label>
			</div>
			<div class="modal-action">
				<button class="btn" onclick={() => (editDetector = null)}>Cancel</button>
				<button
					class="btn btn-primary"
					onclick={updateDetector}
					disabled={updating || !editDetector.name}
				>
					{updating ? 'Saving...' : 'Save'}
				</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={() => (editDetector = null)}></div>
	</div>
{/if}
