<script lang="ts">
	import { onDestroy, onMount } from 'svelte';
	import { basicSetup } from 'codemirror';
	import { EditorState } from '@codemirror/state';
	import { EditorView, keymap } from '@codemirror/view';
	import { python } from '@codemirror/lang-python';
	import {
		autocompletion,
		type Completion,
		type CompletionContext,
		type CompletionResult
	} from '@codemirror/autocomplete';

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

	function quotedDetectorRange(ctx: CompletionContext): { from: number; to: number } | null {
		const line = ctx.state.doc.lineAt(ctx.pos);
		const before = line.text.slice(0, ctx.pos - line.from);
		const match = /(?:name\s*=\s*|use_detector\s*\(\s*)(["'])((?:\\.|(?!\1).)*)$/.exec(before);
		if (!match) return null;
		return { from: ctx.pos - match[2].length, to: ctx.pos };
	}

	function completionSource(ctx: CompletionContext): CompletionResult | null {
		const quoted = quotedDetectorRange(ctx);
		if (quoted) {
			if (!detectorNames.length) return null;
			return {
				from: quoted.from,
				to: quoted.to,
				options: detectorNames.map(
					(name): Completion => ({
						label: name,
						type: 'variable',
						detail: 'detector',
						apply: (view, _completion, from, to) => {
							view.dispatch({
								changes: { from, to, insert: name },
								selection: { anchor: from + name.length }
							});
						}
					})
				)
			};
		}
		const word = ctx.matchBefore(/[\w.]*/);
		if (!word || (word.from === word.to && !ctx.explicit)) return null;
		const options = SNIPPETS.map((s) => ({
			label: s.label,
			type: 'snippet' as const,
			detail: s.detail,
			apply: s.apply
		}));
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
