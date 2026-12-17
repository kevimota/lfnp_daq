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
		{ label: 'Experiment(...)', detail: 'top-level experiment', apply: 'Experiment(name="")' },
		{ label: 'use_detector("...")', detail: 'reference a backend detector', apply: 'use_detector("")' },
		{ label: 'DetectorRef(...)', detail: 'detector reference', apply: 'DetectorRef(name="")' },
		{
			label: 'EnvCorrection(...)',
			detail: 'environmental HV correction',
			apply: 'EnvCorrection(sensor="", params={"T": "temperature"}, formula="V0", constants={})'
		},
		{ label: 'V965(...)', detail: 'QDC module', apply: 'V965(name="", base_address=0x0)' },
		{ label: 'V1190(...)', detail: 'TDC module', apply: 'V1190(name="", base_address=0x0)' },
		{ label: 'ReadoutGroup(...)', detail: 'readout topology', apply: 'ReadoutGroup(name="", modules=[])' }
	];

	const CONSTRUCTOR_TYPES: Record<string, string> = {
		Experiment: 'Experiment',
		DetectorRef: 'DetectorRef',
		EnvCorrection: 'EnvCorrection',
		V1718Crate: 'V1718Crate',
		V965: 'V965',
		V1190: 'V1190',
		V1290: 'V1290',
		ReadoutGroup: 'ReadoutGroup',
		ScalerReadout: 'ScalerReadout',
		Digitizer: 'Digitizer'
	};

	const RETURN_TYPES: Record<string, string> = {
		add_detector: 'DetectorRef',
		add_vme_crate: 'V1718Crate',
		add_digitizer: 'Digitizer',
		add_readout_group: 'ReadoutGroup',
		add_scaler_readout: 'ScalerReadout',
		add_module: 'VMEBase',
		set_enabled_channels: 'VMEBase'
	};

	const DSL_METHODS: Record<string, { name: string; detail: string }[]> = {
		Experiment: [
			{ name: 'add_detector', detail: 'add a DetectorRef' },
			{ name: 'add_vme_crate', detail: 'add a V1718Crate' },
			{ name: 'add_digitizer', detail: 'add a Digitizer' },
			{ name: 'add_readout_group', detail: 'add a ReadoutGroup' },
			{ name: 'add_scaler_readout', detail: 'add a ScalerReadout' }
		],
		VMEBase: [{ name: 'set_enabled_channels', detail: 'enable channels' }],
		V1718Crate: [{ name: 'add_module', detail: 'add a VME module' }]
	};

	const VME_TYPES = new Set(['VMEBase', 'V965', 'V1190', 'V1290']);

	const editorTheme = EditorView.theme(
		{
			'&': { color: 'var(--color-base-content)', backgroundColor: 'var(--color-base-100)' },
			'.cm-content': { caretColor: 'var(--color-base-content)' },
			'.cm-gutters': {
				backgroundColor: 'var(--color-base-200)',
				color: 'var(--color-base-content)',
				borderRight: '1px solid var(--color-base-300)'
			},
			'.cm-activeLine': { backgroundColor: 'var(--color-base-200)' },
			'.cm-activeLineGutter': { backgroundColor: 'var(--color-base-300)' },
			'&.cm-focused .cm-selectionBackground, .cm-selectionBackground': {
				backgroundColor: 'var(--color-base-300)'
			},
			'.cm-tooltip': {
				backgroundColor: 'var(--color-base-200)',
				color: 'var(--color-base-content)',
				border: '1px solid var(--color-base-300)'
			},
			'.cm-tooltip.cm-tooltip-autocomplete > ul > li[aria-selected]': {
				backgroundColor: 'var(--color-primary)',
				color: 'var(--color-primary-content)'
			},
			'.cm-completionDetail': { color: 'var(--color-base-content)', opacity: '0.6' },
			'.cm-tooltip.cm-completionInfo': {
				backgroundColor: 'var(--color-base-200)',
				color: 'var(--color-base-content)',
				border: '1px solid var(--color-base-300)'
			}
		},
		{ dark: true }
	);

	function inferType(rhs: string): string | null {
		const method = /^\s*[A-Za-z_]\w*\s*\.\s*(\w+)\s*\(/.exec(rhs);
		if (method) return RETURN_TYPES[method[1]] ?? null;
		const ctor = /^\s*([A-Z]\w*)\s*\(/.exec(rhs);
		return ctor ? (CONSTRUCTOR_TYPES[ctor[1]] ?? null) : null;
	}

	function scanVariables(text: string): { name: string; type: string | null }[] {
		const found = new Map<string, string | null>();
		for (const line of text.split('\n')) {
			const match = /^\s*([A-Za-z_]\w*)\s*=\s*(.+)$/.exec(line);
			if (match) found.set(match[1], inferType(match[2]));
		}
		return [...found].map(([name, type]) => ({ name, type }));
	}

	function methodsFor(type: string | null): { name: string; detail: string }[] {
		if (!type) return [];
		const methods = [...(DSL_METHODS[type] ?? [])];
		if (VME_TYPES.has(type)) methods.push(...(DSL_METHODS.VMEBase ?? []));
		return methods;
	}

	function lineBefore(state: EditorState, pos: number): string {
		const line = state.doc.lineAt(pos);
		return line.text.slice(0, pos - line.from);
	}

	function quotedDetectorRange(before: string, pos: number): { from: number; to: number } | null {
		const match = /(?:name\s*=\s*|use_detector\s*\(\s*)(["'])((?:\\.|(?!\1).)*)$/.exec(before);
		if (!match) return null;
		return { from: pos - match[2].length, to: pos };
	}

	function methodCompletion(ctx: CompletionContext, before: string): CompletionResult | null {
		const match = /(?:^|[^\w.])([A-Za-z_]\w*)\.(\w*)$/.exec(before);
		if (!match) return null;
		const variableType = scanVariables(ctx.state.doc.toString()).find((v) => v.name === match[1])?.type;
		const methods = methodsFor(variableType ?? null);
		if (!methods.length) return null;
		const from = ctx.pos - match[2].length;
		return {
			from,
			options: methods.map(
				(method): Completion => ({
					label: method.name,
					type: 'method',
					detail: `${variableType} · ${method.detail}`,
					apply: (view, _completion, rangeFrom, rangeTo) => {
						const insert = `${method.name}()`;
						view.dispatch({
							changes: { from: rangeFrom, to: rangeTo, insert },
							selection: { anchor: rangeFrom + method.name.length + 1 },
							userEvent: 'input.complete'
						});
					}
				})
			)
		};
	}

	function completionSource(ctx: CompletionContext): CompletionResult | null {
		const before = lineBefore(ctx.state, ctx.pos);
		const quoted = quotedDetectorRange(before, ctx.pos);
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
							// Recompute the quoted content range from the live document
							// so auto-inserted closing quotes never truncate the name.
							const pos = view.state.selection.main.head;
							const currentBefore = lineBefore(view.state, pos);
							const current = quotedDetectorRange(currentBefore, pos);
							const start = current ? current.from : from;
							const end = current ? pos : to;
							view.dispatch({
								changes: { from: start, to: end, insert: name },
								selection: { anchor: start + name.length },
								userEvent: 'input.complete'
							});
						}
					})
				)
			};
		}

		const method = methodCompletion(ctx, before);
		if (method) return method;

		const word = ctx.matchBefore(/[A-Za-z_]\w*/) ?? { from: ctx.pos, to: ctx.pos };
		if (word.from === word.to && !ctx.explicit) return null;
		const seen = new Set<string>();
		const options: Completion[] = [];
		for (const variable of scanVariables(ctx.state.doc.toString())) {
			if (seen.has(variable.name)) continue;
			seen.add(variable.name);
			options.push({
				label: variable.name,
				type: 'variable',
				detail: variable.type ?? 'variable',
				apply: variable.name
			});
		}
		for (const snippet of SNIPPETS) {
			if (seen.has(snippet.label)) continue;
			options.push({
				label: snippet.label,
				type: 'snippet',
				detail: snippet.detail,
				apply: snippet.apply
			});
		}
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
					editorTheme,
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
