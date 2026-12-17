<script lang="ts">
	import { onMount } from 'svelte';
	import { env } from '$env/dynamic/public';
	import api from '$lib/api';
	import { formatApiError } from '$lib/apiError';

	interface Props {
		experimentId: number;
		run: any;
		initialTab?: 'files' | 'log';
		onclose?: () => void;
	}

	let { experimentId, run, initialTab = 'files', onclose }: Props = $props();

	const TERMINAL_RUN_STATUSES = [
		'completed',
		'stopped',
		'failed',
		'tripped',
		'needs_operator'
	];
	// Initial value only: parents key this component by run id.
	const startTab = initialTab;
	let tab = $state<'files' | 'log'>(startTab);
	let files: { name: string; size: number }[] = $state([]);
	let log = $state('');
	let error: string | null = $state(null);
	let timer: ReturnType<typeof setInterval> | undefined;

	function apiBase(): string {
		return `${env.PUBLIC_API_URL || 'http://localhost'}:${env.PUBLIC_API_PORT || '8000'}`;
	}

	async function refresh() {
		try {
			if (tab === 'files') {
				const { data } = await api.get(
					`/experiments/${experimentId}/workflow-runs/${run.id}/files`
				);
				files = data;
			} else {
				const { data } = await api.get(
					`/experiments/${experimentId}/workflow-runs/${run.id}/log`,
					{ responseType: 'text' }
				);
				log = data || '';
			}
			error = null;
		} catch (err) {
			error = formatApiError(err, 'Failed to load run details');
		}
	}

	function selectTab(next: 'files' | 'log') {
		tab = next;
		refresh();
	}

	function formatSize(bytes: number): string {
		if (bytes >= 1 << 30) return `${(bytes / (1 << 30)).toFixed(1)} GB`;
		if (bytes >= 1 << 20) return `${(bytes / (1 << 20)).toFixed(1)} MB`;
		if (bytes >= 1 << 10) return `${(bytes / (1 << 10)).toFixed(1)} KB`;
		return `${bytes} B`;
	}

	function triggerBrowserDownload(path: string, filename: string) {
		const token = localStorage.getItem('access_token');
		const a = document.createElement('a');
		a.href = `${apiBase()}${path}${token ? `?token=${encodeURIComponent(token)}` : ''}`;
		a.download = filename;
		a.target = '_blank';
		a.rel = 'noopener';
		document.body.appendChild(a);
		a.click();
		a.remove();
	}

	function downloadFile(name: string) {
		const encoded = name.split('/').map(encodeURIComponent).join('/');
		triggerBrowserDownload(
			`/experiments/${experimentId}/workflow-runs/${run.id}/files/${encoded}`,
			name.split('/').pop() ?? name
		);
	}

	function downloadAll() {
		triggerBrowserDownload(
			`/experiments/${experimentId}/workflow-runs/${run.id}/download`,
			`workflow_${run.id}.zip`
		);
	}

	onMount(() => {
		refresh();
		if (!TERMINAL_RUN_STATUSES.includes(run.effective_status)) {
			timer = setInterval(refresh, 3000);
		}
		return () => {
			if (timer) clearInterval(timer);
		};
	});
</script>

<div class="card bg-base-200">
	<div class="card-body gap-2">
		<div class="flex flex-wrap items-center gap-2">
			<h3 class="font-semibold">Run #{run.id}</h3>
			<div role="tablist" class="tabs tabs-boxed tabs-sm">
				<button role="tab" class="tab" class:tab-active={tab === 'files'} onclick={() => selectTab('files')}>
					Files
				</button>
				<button role="tab" class="tab" class:tab-active={tab === 'log'} onclick={() => selectTab('log')}>Log</button>
			</div>
			{#if tab === 'files'}
				<button class="btn btn-outline btn-xs" onclick={downloadAll}>Download all (zip)</button>
			{/if}
			{#if onclose}
				<button class="btn btn-ghost btn-xs ml-auto" onclick={onclose}>✕</button>
			{/if}
		</div>
		{#if error}<div class="alert alert-error">{error}</div>{/if}
		{#if tab === 'files'}
			{#if files.length}
				<table class="table-zebra table table-xs">
					<thead><tr><th>File</th><th>Size</th><th></th></tr></thead>
					<tbody>
						{#each files as file (file.name)}
							<tr>
								<td class="break-all font-mono text-xs">{file.name}</td>
								<td class="whitespace-nowrap">{formatSize(file.size)}</td>
								<td><button class="btn btn-xs" onclick={() => downloadFile(file.name)}>Download</button></td>
							</tr>
						{/each}
					</tbody>
				</table>
			{:else}
				<p class="text-sm opacity-60">No files yet.</p>
			{/if}
		{:else}
			<pre class="max-h-80 overflow-auto whitespace-pre-wrap rounded-box bg-base-300 p-2 font-mono text-xs">{log || 'No log yet.'}</pre>
		{/if}
	</div>
</div>
