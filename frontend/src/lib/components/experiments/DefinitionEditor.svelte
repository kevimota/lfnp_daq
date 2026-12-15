<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import { basicSetup } from 'codemirror';
	import { EditorState } from '@codemirror/state';
	import { EditorView, keymap } from '@codemirror/view';
	import { python } from '@codemirror/lang-python';
	import { autocompletion, type CompletionContext, type CompletionResult } from '@codemirror/autocomplete';

	interface Props {
		value?: string;
		detectorNames?: string[];
	}

	let { value = $bindable(''), detectorNames = [] }: Props = $props();

	let editorEl: HTMLDivElement | null = null;
	let view: EditorView | null = null;

	const SNIPPETS = [
		{ label: 'Experiment(name=...)', detail: 'top-level experiment', apply: 'Experiment(name="")' },
		{ label: 'use_detector("...")', detail: 'reference a backend detector', apply: 'use_detector("")' },
		{ label: 'DetectorRef(name=...)', detail: 'detector reference', apply: 'DetectorRef(name="")' },
		{
			label: 'EnvCorrection(...)',
			detail: 'environmental HV correction',
			apply: 'EnvCorrection(sensor="", params={"T": "temperature"}, formula="V0", constants={})'
		},
		{ label: 'V965(name=...)', detail: 'QDC module', apply: 'V965(name="", base_address=0x0)' },
		{ label: 'V1190(name=...)', detail: 'TDC module', apply: 'V1190(name="", base_address=0x0)' },
		{ label: 'ReadoutGroup(...)', detail: 'readout topology', apply: 'ReadoutGroup(name="", modules=[])' }
	];

	function completionSource(ctx: CompletionContext): CompletionResult | null {
		const word = ctx.matchBefore(/[\w.]*/);
		if (!word || (word.from === word.to && !ctx.explicit)) return null;
		const options = [
			...SNIPPETS.map((s) => ({ label: s.label, type: 'snippet' as const, detail: s.detail, apply: s.apply })),
			...detectorNames.map((name) => ({ label: name, type: 'variable' as const, detail: 'detector' }))
		];
		return { from: word.from, options };
	}

	onMount(() => {
		if (!editorEl) return;
		view = new EditorView({
			parent: editorEl,
			state: EditorState.create({
				doc: value,
				extensions: [
					basicSetup,
					python(),
					autocompletion({ override: [completionSource] }),
					keymap.of([]),
					EditorView.updateListener.of((update) => {
						if (update.docChanged) value = update.state.doc.toString();
					})
				]
			})
		});
	});

	$effect(() => {
		if (view && value !== view.state.doc.toString()) {
			view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: value } });
		}
	});

	onDestroy(() => view?.destroy());
</script>

<div bind:this={editorEl} class="h-full min-h-96 overflow-auto rounded-lg border border-base-300 bg-base-100 font-mono text-sm"></div>
