<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import Chart from 'chart.js/auto';

	interface Dataset {
		label: string;
		data: number[];
	}

	interface Props {
		title?: string;
		labels?: (number | string)[];
		datasets?: Dataset[];
		chartType?: 'line' | 'bar';
	}

	let { title = '', labels = [], datasets = [], chartType = 'line' }: Props = $props();

	let canvas: HTMLCanvasElement | null = null;
	let chart: InstanceType<typeof Chart> | null = null;

	onMount(() => {
		if (!canvas) return;
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		chart = new Chart(ctx, {
			type: chartType,
			data: {
				labels: [...labels],
				datasets: datasets.map((d, i) => ({
					label: d.label,
					data: [...d.data],
					borderColor: ['#ef4444', '#3b82f6', '#22c55e', '#eab308'][i % 4],
					backgroundColor: ['#ef4444', '#3b82f6', '#22c55e', '#eab308'][i % 4],
					borderWidth: 2,
					pointRadius: 1
				}))
			},
			options: {
				responsive: true,
				maintainAspectRatio: false,
				plugins: { title: { display: !!title, text: title } }
			}
		});
	});

	onDestroy(() => chart?.destroy());
</script>

<div class="h-64 w-full">
	<canvas bind:this={canvas}></canvas>
</div>
