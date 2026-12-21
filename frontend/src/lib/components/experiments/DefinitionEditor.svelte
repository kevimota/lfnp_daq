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
	import { HighlightStyle, syntaxHighlighting } from '@codemirror/language';
	import { tags } from '@lezer/highlight';

	interface DetectorChannel {
		label?: string;
		kind?: string;
		working_value?: number;
		unit?: string;
	}

	interface DetectorInfo {
		name: string;
		channels?: DetectorChannel[];
	}

	interface SensorInfo {
		name: string;
		attributes?: string[];
	}

	interface Props {
		value?: string;
		detectors?: DetectorInfo[];
		sensors?: SensorInfo[];
	}

	let { value = $bindable(''), detectors = [], sensors = [] }: Props = $props();
	const detectorNames = $derived(detectors.map((d) => d.name).filter(Boolean));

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
		{ label: 'V1718Crate(...)', detail: 'VME USB Bridge', apply: 'V1718Crate(link=0)' },
		{ label: 'V965(...)', detail: 'QDC module', apply: 'V965(name="", base_address=0x0)' },
		{ label: 'V1190(...)', detail: 'TDC module', apply: 'V1190(name="", base_address=0x0)' },
		{ label: 'V1290(...)', detail: 'TDC module', apply: 'V1290(name="", base_address=0x0)' },
		{ label: 'ReadoutGroup(...)', detail: 'readout topology', apply: 'ReadoutGroup(name="", modules=[])' },
		{ label: 'DigitizerDT5742(...)', detail: 'DT5742 digitizer', apply: 'DigitizerDT5742(name="", link=0)' },
		{ label: 'DigitizerDT5743(...)', detail: 'DT5743 digitizer', apply: 'DigitizerDT5743(name="", link=0)' },
		{ label: 'TR0 preset: ECL', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="falling", fast_trigger_threshold_mv=0, fast_trigger_offset_mv=-662' },
		{ label: 'TR0 preset: NIM (0 to -800 mV)', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="falling", fast_trigger_threshold_mv=-400, fast_trigger_offset_mv=0' },
		{ label: 'TR0 preset: Negative 0 to -400 mV', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="falling", fast_trigger_threshold_mv=-200, fast_trigger_offset_mv=0' },
		{ label: 'TR0 preset: Negative 0 to -200 mV', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="falling", fast_trigger_threshold_mv=-100, fast_trigger_offset_mv=0' },
		{ label: 'TR0 preset: Bipolar', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="rising", fast_trigger_threshold_mv=0, fast_trigger_offset_mv=0' },
		{ label: 'TR0 preset: TTL / Positive >= 2 V', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="rising", fast_trigger_threshold_mv=0, fast_trigger_offset_mv=625' },
		{ label: 'TR0 preset: Positive 0 to 2 V', detail: 'DT5742 fast trigger preset', apply: 'fast_trigger=True, fast_trigger_edge="rising", fast_trigger_threshold_mv=0, fast_trigger_offset_mv=276' },
		{
			label: 'ScalerReadout(...)',
			detail: 'scaler readout',
			apply: 'ScalerReadout(name="", interval_seconds=10.0)'
		}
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
		DigitizerDT5742: 'DigitizerDT5742',
		DigitizerDT5743: 'DigitizerDT5743'
	};

	const RETURN_TYPES: Record<string, string> = {
		add_detector: 'DetectorRef',
		add_vme_crate: 'V1718Crate',
		add_digitizer: 'DigitizerDT5742',
		add_readout_group: 'ReadoutGroup',
		add_scaler_readout: 'ScalerReadout',
		add_module: 'VMEBase',
		set_enabled_channels: 'VMEBase'
	};

	const DSL_METHODS: Record<string, { name: string; detail: string }[]> = {
		Experiment: [
			{ name: 'add_detector', detail: 'add a DetectorRef' },
			{ name: 'add_vme_crate', detail: 'add a V1718Crate' },
			{ name: 'add_digitizer', detail: 'add a DigitizerDT5742/DT5743' },
			{ name: 'add_readout_group', detail: 'add a ReadoutGroup' },
			{ name: 'add_scaler_readout', detail: 'add a ScalerReadout' }
		],
		VMEBase: [{ name: 'set_enabled_channels', detail: 'enable channels' }],
		V1718Crate: [{ name: 'add_module', detail: 'add a VME module' }]
	};

	const VME_TYPES = new Set(['VMEBase', 'V965', 'V1190', 'V1290']);

	const CONSTRUCTOR_ENUMS: Record<string, { value: string; type: 'str' | 'number' }[]> = {
		edge_mode: ['leading', 'trailing', 'both', 'pair'].map((value) => ({ value, type: 'str' })),
		trigger_mode: ['random', 'external'].map((value) => ({ value, type: 'str' })),
		resolution_ps: ['25', '100', '200', '800'].map((value) => ({ value, type: 'number' })),
		dead_time_ns: ['5', '10', '30', '100'].map((value) => ({ value, type: 'number' })),
		threshold_step: ['2', '16'].map((value) => ({ value, type: 'number' })),
		link: Array.from({ length: 20 }, (_, i) => ({ value: String(i), type: 'number' as const })),
		fast_trigger_edge: ['rising', 'falling'].map((value) => ({ value, type: 'str' as const })),
		'DigitizerDT5742.sampling_frequency_ghz': ['5.0', '2.5', '1.0', '0.75'].map((value) => ({
			value,
			type: 'number' as const
		})),
		'DigitizerDT5743.sampling_frequency_ghz': ['3.2', '1.6', '0.8', '0.4'].map((value) => ({
			value,
			type: 'number' as const
		}))
	};

	interface Param {
		name: string;
		type: string;
		def?: string;
		detail: string;
	}

	const P = (name: string, type: string, detail: string, def?: string): Param => ({
		name,
		type,
		detail,
		def
	});

	const V1190_PARAMS: Param[] = [
		P('name', 'str', 'module name'),
		P('base_address', 'int', 'VME base address'),
		P('n_channels', 'int', 'channels: V1190A 128, V1190B 64', '128'),
		P('resolution_ps', 'int', 'time resolution: 25, 100, 200, 800', '100'),
		P('edge_mode', 'str', 'pair, trailing, leading, both', '"leading"'),
		P('trigger_matching', 'bool', 'trigger matching mode', 'True'),
		P('window_width_ns', 'float', 'trigger window width'),
		P('window_offset_ns', 'float', 'trigger window offset'),
		P('extra_search_ns', 'float', 'extra search window'),
		P('reject_margin_ns', 'float', 'reject margin'),
		P('subtract_trigger_time', 'bool', 'subtract trigger time', 'False'),
		P('dead_time_ns', 'int', 'dead time: 5, 10, 30, 100'),
		P('tdc_header_trailer', 'bool', 'header/trailer', 'True'),
		P('error_mark', 'bool', 'error marking', 'True'),
		P('error_bypass', 'bool', 'error bypass', 'False'),
		P('error_types', 'int', 'error types to mark'),
		P('max_hits_per_event', 'int', 'max hits per event'),
		P('fifo_size', 'int', 'FIFO size setting'),
		P('channel_enable_mask', 'int', 'channel enable bitmask'),
		P('enabled_channels', 'List[int]', 'enabled channel indices'),
		P('global_offset', 'tuple', '(coarse, fine) offset'),
		P('channel_adjust', 'Dict[int, int]', 'per-channel adjustment'),
		P('rc_adjust', 'Dict[int, int]', 'RC adjust (V1290 only)'),
		P('geo', 'int', 'geographic address 0-31'),
		P('interrupt_level', 'int', 'interrupt level 0-7'),
		P('interrupt_vector', 'int', 'interrupt vector'),
		P('almost_full', 'int', 'almost full watermark'),
		P('blt_event_number', 'int', 'BLT event number'),
		P('out_prog', 'int', 'output program setting'),
		P('control', 'Dict[str, bool]', 'control register settings'),
		P('pair_leading_resolution_ps', 'int', 'pair leading edge resolution'),
		P('pair_width_resolution_ps', 'int', 'pair width resolution')
	];

	const V1290_PARAMS: Param[] = V1190_PARAMS.map((param) =>
		param.name === 'n_channels'
			? P('n_channels', 'int', 'channels: V1290A 32, V1290N 16', '32')
			: param
	);

	const CONSTRUCTOR_PARAMS: Record<string, Param[]> = {
		Experiment: [
			P('name', 'str', 'experiment name'),
			P('description', 'str', 'optional description', '""')
		],
		DetectorRef: [
			P('name', 'str', 'detector name in the database'),
			P('working_values', 'Dict[str, float]', 'per-channel voltage override'),
			P('correction', 'EnvCorrection', 'environmental correction model')
		],
		EnvCorrection: [
			P('sensor', 'str', 'sensor name in sensor_data'),
			P('params', 'Dict[str, str]', 'formula variable -> sensor attribute'),
			P('formula', 'str', 'safe arithmetic HV formula'),
			P('constants', 'Dict[str, float]', 'fixed formula constants'),
			P('deadband_v', 'float', 'minimum change to adjust', '1.0'),
			P('max_step_v', 'float', 'max change per evaluation', '5.0'),
			P('max_deviation_v', 'float', 'max deviation from V0', '50.0'),
			P('max_sensor_age_seconds', 'float', 'max sensor reading age', '300.0'),
			P('interval_seconds', 'float', 'min time between corrections', '60.0'),
			P('reference_conditions', 'Dict[str, float]', 'reference conditions metadata')
		],
		V965: [
			P('name', 'str', 'module name'),
			P('base_address', 'int', 'VME base address'),
			P('n_channels', 'int', 'channels: 16 or 8 (V965A)', '16'),
			P('iped', 'int', 'pedestal current 0-255'),
			P('threshold', 'int', 'channel threshold 0-255'),
			P('fast_clear_us', 'float', 'fast clear window 7-38.5 us'),
			P('zero_suppression', 'bool', 'zero suppression', 'True'),
			P('overflow_suppression', 'bool', 'overflow suppression', 'True'),
			P('sliding_scale', 'bool', 'sliding scale correction', 'True'),
			P('slide_sub', 'bool', 'slide sub mode', 'False'),
			P('threshold_step', 'int', 'threshold step: 2 or 16', '16'),
			P('empty_enable', 'bool', 'empty event readout', 'False'),
			P('auto_incr', 'bool', 'auto increment', 'True'),
			P('all_triggers', 'bool', 'all triggers', 'True'),
			P('offline', 'bool', 'offline mode', 'False'),
			P('test_acq', 'bool', 'test acquisition mode', 'False'),
			P('slide_constant', 'int', 'slide constant value'),
			P('geo', 'int', 'geographic address 0-31'),
			P('crate_number', 'int', 'crate number'),
			P('event_trigger', 'int', 'event trigger setting'),
			P('interrupt_level', 'int', 'interrupt level 0-7'),
			P('interrupt_vector', 'int', 'interrupt vector'),
			P('block_transfer', 'Dict[str, bool]', 'block transfer settings'),
			P('channels', 'List[Dict[str, Any]]', 'channel config: [{channel, pedestal, threshold}]')
		],
		V1190: V1190_PARAMS,
		V1290: V1290_PARAMS,
		V1718Crate: [
			P('link', 'int', 'USB link number 0-19', '0'),
			P('name', 'str', 'crate name (default Crate_{link})')
		],
		ReadoutGroup: [
			P('modules', 'List[VMEBase | DigitizerDT5742 | DigitizerDT5743]', 'modules in this group'),
			P('trigger_source', 'DetectorRef', 'optional detector trigger source'),
			P('use_blt', 'bool', 'use block transfer', 'True'),
			P('max_events', 'int', 'max events before stopping')
		],
		ScalerReadout: [
			P('name', 'str', 'scaler name'),
			P('interval_seconds', 'float', 'readout interval', '10.0'),
			P('channels', 'List[int]', 'channel indices (default all)')
		],
		DigitizerDT5742: [
			P('name', 'str', 'digitizer name'),
			P('link', 'int', 'digitizer link number 0-19', '0'),
			P('fast_trigger', 'bool', 'enable TR0 fast trigger (external task trigger)', 'False'),
			P('fast_trigger_edge', 'str', 'TR0 edge: rising or falling', '"rising"'),
			P('fast_trigger_threshold_mv', 'float | List[float]', 'TR0 threshold mV: single value or per-group list', '0.0'),
			P('fast_trigger_offset_mv', 'float | List[float]', 'TR0 DC offset mV: single value or per-group list', '0.0'),
			P('fast_trigger_digitizing', 'bool', 'digitize the TR0 signal', 'False'),
			P('sampling_frequency_ghz', 'float', 'sampling frequency in GHz', '5.0'),
			P('record_length', 'int', 'record length in samples (DT5742 fixed at 1024)'),
			P('post_trigger_size', 'int', 'post-trigger size (%)', '0'),
			P('dc_offset', 'int | List[int]', 'DC offset DAC code: single value for all channels, or comma list per channel', '0'),
			P('channels', 'List[int]', 'enabled channel indices (default all)')
		],
		DigitizerDT5743: [
			P('name', 'str', 'digitizer name'),
			P('link', 'int', 'digitizer link number 0-19', '0'),
			P('sampling_frequency_ghz', 'float', 'sampling frequency in GHz', '3.2'),
			P('record_length', 'int', 'record length in samples'),
			P('post_trigger_size', 'int', 'post-trigger size (%)', '0'),
			P('dc_offset', 'int | List[int]', 'DC offset DAC code: single value for all channels, or comma list per channel', '0'),
			P('channels', 'List[int]', 'enabled channel indices (default all)')
		]
	};

	// Dark-theme syntax colors. The default highlight style renders
	// True/False/None (tags.bool/atom) as dark blue (#219), unreadable here.
	// Colors come from the app theme variables so the editor matches it.
	const editorHighlight = HighlightStyle.define([
		{ tag: tags.keyword, color: 'var(--color-primary)', fontWeight: 'bold' },
		{ tag: [tags.atom, tags.bool], color: 'var(--color-primary)', fontWeight: 'bold' },
		{ tag: [tags.literal, tags.inserted], color: 'var(--color-accent)' },
		{ tag: [tags.string, tags.deleted], color: 'var(--color-accent)' },
		{ tag: [tags.regexp, tags.escape, tags.special(tags.string)], color: 'var(--color-secondary)' },
		{ tag: tags.number, color: 'var(--color-secondary)' },
		{ tag: tags.definition(tags.variableName), color: 'var(--color-accent)' },
		{ tag: tags.local(tags.variableName), color: 'var(--color-base-content)' },
		{ tag: [tags.typeName, tags.namespace], color: 'var(--color-secondary)' },
		{ tag: tags.className, color: 'var(--color-secondary)' },
		{ tag: [tags.special(tags.variableName), tags.macroName], color: 'var(--color-secondary)' },
		{ tag: tags.definition(tags.propertyName), color: 'var(--color-accent)' },
		{ tag: tags.comment, color: 'color-mix(in srgb, var(--color-base-content) 50%, transparent)', fontStyle: 'italic' },
		{ tag: tags.meta, color: 'color-mix(in srgb, var(--color-base-content) 50%, transparent)' },
		{ tag: tags.link, textDecoration: 'underline' },
		{ tag: tags.heading, textDecoration: 'underline', fontWeight: 'bold' },
		{ tag: tags.emphasis, fontStyle: 'italic' },
		{ tag: tags.strong, fontWeight: 'bold' },
		{ tag: tags.strikethrough, textDecoration: 'line-through' },
		{ tag: [tags.url, tags.contentSeparator, tags.labelName], color: 'var(--color-accent)' },
		{ tag: tags.invalid, color: 'var(--color-error)' }
	]);

	const editorTheme = EditorView.theme(
		{
			'&': { color: 'var(--color-base-content)', backgroundColor: 'var(--color-base-100)' },
			'.cm-content': { caretColor: 'var(--color-base-content)' },
			'.cm-gutters': {
				backgroundColor: 'var(--color-base-200)',
				color: 'var(--color-base-content)',
				borderRight: '1px solid var(--color-base-300)'
			},
			// Translucent so the selection layer painted underneath stays visible
			// on the active (single) line.
			'.cm-activeLine': {
				backgroundColor: 'color-mix(in srgb, var(--color-base-200) 40%, transparent)'
			},
			'.cm-activeLineGutter': { backgroundColor: 'var(--color-base-300)' },
			// CodeMirror's drawSelection uses higher-specificity base rules
			// (&dark .cm-selectionBackground and the focused selectionLayer
			// variant); match them exactly so ours win the cascade.
			'& .cm-selectionBackground': {
				backgroundColor: 'rgba(49, 103, 255, 0.4) !important'
			},
			'&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground': {
				backgroundColor: 'rgba(49, 103, 255, 0.4) !important'
			},
			'.cm-content ::selection': {
				backgroundColor: 'rgba(49, 103, 255, 0.4) !important'
			},
			'& .cm-selectionMatch': {
				backgroundColor: 'rgba(56, 189, 248, 0.2)'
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

	function constructorArgContext(
		state: EditorState,
		pos: number
	): { className: string; tokenFrom: number; used: Set<string> } | null {
		const text = state.doc.sliceString(0, pos);
		const stack: { className: string | null; open: number }[] = [];
		let quote: string | null = null;
		let escaped = false;
		for (let i = 0; i < text.length; i++) {
			const ch = text[i];
			if (quote) {
				if (escaped) escaped = false;
				else if (ch === '\\') escaped = true;
				else if (ch === quote) quote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				continue;
			}
			if (ch === '#') {
				const nl = text.indexOf('\n', i);
				if (nl === -1) return null;
				i = nl;
				continue;
			}
			if (ch === '(') {
				let j = i - 1;
				while (j >= 0 && /\s/.test(text[j])) j--;
				const end = j + 1;
				while (j >= 0 && /[A-Za-z0-9_]/.test(text[j])) j--;
				const name = text.slice(j + 1, end);
				stack.push({ className: CONSTRUCTOR_PARAMS[name] ? name : null, open: i });
			} else if (ch === ')') {
				stack.pop();
			}
		}
		if (quote) return null;
		const top = stack[stack.length - 1];
		if (!top?.className) return null;

		const args = text.slice(top.open + 1);
		const used = new Set<string>();
		let depth = 0;
		let argQuote: string | null = null;
		let argEscaped = false;
		let segmentStart = 0;
		const recordUsed = (segment: string) => {
			const match = /^\s*([A-Za-z_]\w*)\s*=/.exec(segment);
			if (match) used.add(match[1]);
		};
		for (let i = 0; i < args.length; i++) {
			const ch = args[i];
			if (argQuote) {
				if (argEscaped) argEscaped = false;
				else if (ch === '\\') argEscaped = true;
				else if (ch === argQuote) argQuote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				argQuote = ch;
				continue;
			}
			if (ch === '(' || ch === '[' || ch === '{') depth++;
			else if (ch === ')' || ch === ']' || ch === '}') depth = Math.max(0, depth - 1);
			else if (ch === ',' && depth === 0) {
				recordUsed(args.slice(segmentStart, i));
				segmentStart = i + 1;
			}
		}
		const current = args.slice(segmentStart);
		const trimmed = current.trim();
		if (trimmed.includes('=') || !/^[A-Za-z_]\w*$/.test(trimmed) && trimmed !== '') return null;
		return { className: top.className, tokenFrom: pos - trimmed.length, used };
	}

	interface WorkingValuesContext {
		detectorName: string | null;
		tokenFrom: number;
		to: number;
		quoted: boolean;
		quote: string;
		used: Set<string>;
	}

	function getCallStack(text: string): { name: string; open: number }[] {
		const stack: { name: string; open: number }[] = [];
		let quote: string | null = null;
		let escaped = false;
		for (let i = 0; i < text.length; i++) {
			const ch = text[i];
			if (quote) {
				if (escaped) escaped = false;
				else if (ch === '\\') escaped = true;
				else if (ch === quote) quote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				continue;
			}
			if (ch === '#') {
				const nl = text.indexOf('\n', i);
				if (nl === -1) break;
				i = nl;
				continue;
			}
			if (ch === '(') {
				let j = i - 1;
				while (j >= 0 && /\s/.test(text[j])) j--;
				const end = j + 1;
				while (j >= 0 && /[A-Za-z0-9_]/.test(text[j])) j--;
				stack.push({ name: text.slice(j + 1, end), open: i });
			} else if (ch === ')') {
				stack.pop();
			}
		}
		return stack;
	}

	function findCallOpen(text: string, name: string): number | null {
		const stack = getCallStack(text);
		for (let i = stack.length - 1; i >= 0; i--) {
			if (stack[i].name === name) return stack[i].open;
		}
		return null;
	}

	function currentArgSegment(args: string): string {
		let depth = 0;
		let quote: string | null = null;
		let escaped = false;
		let start = 0;
		for (let i = 0; i < args.length; i++) {
			const ch = args[i];
			if (quote) {
				if (escaped) escaped = false;
				else if (ch === '\\') escaped = true;
				else if (ch === quote) quote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				continue;
			}
			if (ch === '(' || ch === '[' || ch === '{') depth++;
			else if (ch === ')' || ch === ']' || ch === '}') depth = Math.max(0, depth - 1);
			else if (ch === ',' && depth === 0) start = i + 1;
		}
		return args.slice(start);
	}

	function workingValuesContext(state: EditorState, pos: number): WorkingValuesContext | null {
		const text = state.doc.sliceString(0, pos);
		const callOpen = findCallOpen(text, 'DetectorRef');
		if (callOpen === null) return null;
		const callText = text.slice(callOpen + 1);
		const lastAssignment = [...callText.matchAll(/(?:^|[,(])\s*working_values\s*=\s*\{/g)].pop();
		if (!lastAssignment) return null;
		const braceOpen = callOpen + 1 + lastAssignment.index! + lastAssignment[0].length - 1;
		const nameMatch = /(?:^|[,(])\s*name\s*=\s*(["'])((?:\\.|(?!\1).)*)\1/.exec(callText);
		const detectorName = nameMatch ? nameMatch[2].replace(/\\(.)/g, '$1') : null;

		let depth = 1;
		let quote: string | null = null;
		let quoteStart = -1;
		let escaped = false;
		let colonSeen = false;
		let segmentStart = braceOpen + 1;
		const used = new Set<string>();
		const recordUsed = (segment: string) => {
			const match = /^\s*(?:["']([^"']+)["']|([A-Za-z_]\w*))\s*:/.exec(segment);
			if (match) used.add(match[1] ?? match[2]);
		};

		for (let i = braceOpen + 1; i < text.length; i++) {
			const ch = text[i];
			if (quote) {
				if (escaped) escaped = false;
				else if (ch === '\\') escaped = true;
				else if (ch === quote) quote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				quoteStart = i;
				escaped = false;
				continue;
			}
			if (ch === '{' || ch === '[' || ch === '(') {
				depth++;
				continue;
			}
			if (ch === '}' || ch === ']' || ch === ')') {
				depth--;
				if (depth === 0) return null;
				continue;
			}
			if (depth === 1 && ch === ':') colonSeen = true;
			if (depth === 1 && ch === ',') {
				recordUsed(text.slice(segmentStart, i));
				segmentStart = i + 1;
				colonSeen = false;
			}
		}

		if (depth !== 1) return null;
		if (quote) {
			if (colonSeen) return null;
			return { detectorName, tokenFrom: quoteStart + 1, to: pos, quoted: true, quote, used };
		}
		if (colonSeen) return null;
		const current = text.slice(segmentStart, pos);
		const trimmed = current.trim();
		if (trimmed && !/^[A-Za-z_]\w*$/.test(trimmed)) return null;
		return {
			detectorName,
			tokenFrom: pos - trimmed.length,
			to: pos,
			quoted: false,
			quote: '"',
			used
		};
	}

	function quotedSensorRange(
		before: string,
		pos: number
	): { from: number; to: number; quote: string } | null {
		const match = /(?:^|[,(])\s*sensor\s*=\s*(["'])((?:\\.|(?!\1).)*)$/.exec(before);
		if (!match) return null;
		return { from: pos - match[2].length, to: pos, quote: match[1] };
	}

	function envParamsValueContext(
		state: EditorState,
		pos: number
	): { tokenFrom: number; to: number; quote: string; sensorName: string | null; used: Set<string> } | null {
		const text = state.doc.sliceString(0, pos);
		const callOpen = findCallOpen(text, 'EnvCorrection');
		if (callOpen === null) return null;
		const callText = text.slice(callOpen + 1);
		const lastAssignment = [...callText.matchAll(/(?:^|[,(])\s*params\s*=\s*\{/g)].pop();
		if (!lastAssignment) return null;
		const braceOpen = callOpen + 1 + lastAssignment.index! + lastAssignment[0].length - 1;
		const sensorMatch = /(?:^|[,(])\s*sensor\s*=\s*(["'])((?:\\.|(?!\1).)*)\1/.exec(callText);
		const sensorName = sensorMatch ? sensorMatch[2].replace(/\\(.)/g, '$1') : null;

		let depth = 1;
		let quote: string | null = null;
		let quoteStart = -1;
		let escaped = false;
		let colonSeen = false;
		let segmentStart = braceOpen + 1;
		const used = new Set<string>();
		const recordUsed = (segment: string) => {
			const match = /^\s*(?:["'][^"']*["']|[A-Za-z_]\w*)\s*:\s*["']([^"']*)["']/.exec(segment);
			if (match) used.add(match[1]);
		};

		for (let i = braceOpen + 1; i < text.length; i++) {
			const ch = text[i];
			if (quote) {
				if (escaped) escaped = false;
				else if (ch === '\\') escaped = true;
				else if (ch === quote) quote = null;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				quoteStart = i;
				escaped = false;
				continue;
			}
			if (ch === '{' || ch === '[' || ch === '(') {
				depth++;
				continue;
			}
			if (ch === '}' || ch === ']' || ch === ')') {
				depth--;
				if (depth === 0) return null;
				continue;
			}
			if (depth === 1 && ch === ':') colonSeen = true;
			if (depth === 1 && ch === ',') {
				recordUsed(text.slice(segmentStart, i));
				segmentStart = i + 1;
				colonSeen = false;
			}
		}

		if (depth !== 1 || !quote || !colonSeen) return null;
		return { tokenFrom: quoteStart + 1, to: pos, quote, sensorName, used };
	}

	function formulaContext(
		state: EditorState,
		pos: number
	): { tokenFrom: number; to: number; partial: string; symbols: { label: string; detail: string }[] } | null {
		const text = state.doc.sliceString(0, pos);
		const callOpen = findCallOpen(text, 'EnvCorrection');
		if (callOpen === null) return null;
		const callText = text.slice(callOpen + 1);
		const match = /(?:^|[,(])\s*formula\s*=\s*(["'])((?:\\.|(?!\1)[\s\S])*)$/.exec(callText);
		if (!match) return null;
		const content = match[2];
		const wordMatch = /([A-Za-z_]\w*)$/.exec(content);
		const partial = wordMatch ? wordMatch[1] : '';
		const tokenFrom = pos - partial.length;

		const keysFromDict = (name: string): string[] => {
			const dict = new RegExp(`(?:^|[,(])\\s*${name}\\s*=\\s*\\{([\\s\\S]*?)\\}`).exec(callText);
			if (!dict) return [];
			const keys: string[] = [];
			for (const key of dict[1].matchAll(/(?:^|,)\s*(?:["']([A-Za-z_]\w*)["']|([A-Za-z_]\w*))\s*:/g)) {
				keys.push(key[1] ?? key[2]);
			}
			return keys;
		};
		const seen = new Set<string>();
		const symbols: { label: string; detail: string }[] = [];
		const add = (label: string, detail: string) => {
			if (seen.has(label)) return;
			seen.add(label);
			symbols.push({ label, detail });
		};
		add('V0', 'working voltage variable');
		for (const key of keysFromDict('params')) add(key, 'params variable');
		for (const key of keysFromDict('constants')) add(key, 'formula constant');
		add('exp', 'function e^x');
		add('log', 'natural logarithm');
		add('sqrt', 'square root');
		return { tokenFrom, to: pos, partial, symbols };
	}

	function constructorValueContext(
		state: EditorState,
		pos: number
	):
		| {
				tokenFrom: number;
				to: number;
				quoted: boolean;
				quote: string;
				options: { label: string; quoted: boolean; detail: string }[];
		  }
		| null {
		const text = state.doc.sliceString(0, pos);
		const stack = getCallStack(text);
		const frame = stack[stack.length - 1];
		if (!frame || !CONSTRUCTOR_PARAMS[frame.name]) return null;
		const current = currentArgSegment(text.slice(frame.open + 1));
		const match = /^\s*([A-Za-z_]\w*)\s*=\s*([\s\S]*)$/.exec(current);
		if (!match) return null;
		const param = CONSTRUCTOR_PARAMS[frame.name].find((p) => p.name === match[1]);
		if (!param) return null;

		const valueRaw = match[2].trim();
		let quoted = false;
		let quote = '"';
		let typed = valueRaw;
		// Float values may contain a decimal point (e.g. sampling_frequency_ghz=2.)
		const tokenPattern = param.type.includes('float') ? /^[\d.]*$/ : /^\w*$/;
		if (valueRaw.startsWith('"') || valueRaw.startsWith("'")) {
			quoted = true;
			quote = valueRaw[0];
			typed = valueRaw.slice(1);
			if (!tokenPattern.test(typed)) return null;
		} else if (valueRaw && !tokenPattern.test(valueRaw)) {
			return null;
		}
		const tokenFrom = pos - typed.length;

		const enumValues =
			CONSTRUCTOR_ENUMS[`${frame.name}.${param.name}`] ?? CONSTRUCTOR_ENUMS[param.name];
		if (enumValues) {
			if (enumValues.some((item) => item.value === typed)) return null;
			return {
				tokenFrom,
				to: pos,
				quoted,
				quote,
				options: enumValues.map((item) => ({
					label: item.value,
					quoted: item.type === 'str',
					detail: `${item.type} · ${param.detail}`
				}))
			};
		}
		if (param.type === 'bool') {
			if (typed === 'True' || typed === 'False') return null;
			return {
				tokenFrom,
				to: pos,
				quoted,
				quote,
				options: ['True', 'False'].map((value) => ({
					label: value,
					quoted: false,
					detail: `bool · ${param.detail}`
				}))
			};
		}
		return null;
	}

	function channelDetail(channel: DetectorChannel): string {
		const kind = channel.kind ? channel.kind.toUpperCase() : '';
		const value =
			channel.working_value !== undefined
				? `${channel.working_value}${channel.unit ? ` ${channel.unit}` : ''}`
				: '';
		return [kind, value].filter(Boolean).join(' · ') || 'detector channel';
	}

	function completionSource(ctx: CompletionContext): CompletionResult | null {
		const before = lineBefore(ctx.state, ctx.pos);
		const workingValues = workingValuesContext(ctx.state, ctx.pos);
		if (workingValues) {
			const channels = (detectors.find((d) => d.name === workingValues.detectorName)?.channels ?? [])
				.filter((channel) => channel.label && !workingValues.used.has(channel.label));
			const seen = new Set<string>();
			const options: Completion[] = [];
			for (const channel of channels) {
				const label = channel.label!;
				if (seen.has(label)) continue;
				seen.add(label);
				options.push({
					label,
					type: 'property',
					detail: channelDetail(channel),
					apply: (view, _completion, from, to) => {
						const pos = view.state.selection.main.head;
						const current = workingValuesContext(view.state, pos);
						const start = current ? current.tokenFrom : from;
						const end = current ? current.to : pos;
						if (current?.quoted) {
							const hasClosing = view.state.doc.sliceString(pos, pos + 1) === current.quote;
							view.dispatch({
								changes: {
									from: start,
									to: end,
									insert: hasClosing ? label : `${label}${current.quote}`
								},
								selection: { anchor: start + label.length + 1 },
								userEvent: 'input.complete'
							});
						} else {
							const insert = `"${label}"`;
							view.dispatch({
								changes: { from: start, to: end, insert },
								selection: { anchor: start + insert.length },
								userEvent: 'input.complete'
							});
						}
					}
				});
			}
			if (!options.length) return { from: workingValues.tokenFrom, to: workingValues.to, options: [] };
			return { from: workingValues.tokenFrom, to: workingValues.to, options };
		}

		const sensorQuoted = quotedSensorRange(before, ctx.pos);
		if (sensorQuoted) {
			const sensorNames = sensors.map((s) => s.name).filter(Boolean);
			return {
				from: sensorQuoted.from,
				to: sensorQuoted.to,
				options: sensorNames.map((name): Completion => {
					const attrs = sensors.find((s) => s.name === name)?.attributes ?? [];
					return {
						label: name,
						type: 'variable',
						detail: attrs.length ? `sensor · ${attrs.join(', ')}` : 'sensor',
						apply: (view, _completion, from, to) => {
							const pos = view.state.selection.main.head;
							const currentBefore = lineBefore(view.state, pos);
							const current = quotedSensorRange(currentBefore, pos);
							const start = current ? current.from : from;
							const end = current ? current.to : pos;
							const quote = current ? current.quote : '"';
							const hasClosing = view.state.doc.sliceString(pos, pos + 1) === quote;
							view.dispatch({
								changes: {
									from: start,
									to: end,
									insert: hasClosing ? name : `${name}${quote}`
								},
								selection: { anchor: start + name.length + 1 },
								userEvent: 'input.complete'
							});
						}
					};
				})
			};
		}

		const paramsValue = envParamsValueContext(ctx.state, ctx.pos);
		if (paramsValue) {
			const attrs = (
				sensors.find((s) => s.name === paramsValue.sensorName)?.attributes ?? []
			).filter((attr) => !paramsValue.used.has(attr));
			if (!attrs.length) return { from: paramsValue.tokenFrom, to: paramsValue.to, options: [] };
			return {
				from: paramsValue.tokenFrom,
				to: paramsValue.to,
				options: attrs.map(
					(attr): Completion => ({
						label: attr,
						type: 'property',
						detail: paramsValue.sensorName ? `${paramsValue.sensorName} attribute` : 'sensor attribute',
						apply: (view, _completion, from, to) => {
							const pos = view.state.selection.main.head;
							const current = envParamsValueContext(view.state, pos);
							const start = current ? current.tokenFrom : from;
							const end = current ? current.to : pos;
							const quote = current ? current.quote : '"';
							const hasClosing = view.state.doc.sliceString(pos, pos + 1) === quote;
							view.dispatch({
								changes: {
									from: start,
									to: end,
									insert: hasClosing ? attr : `${attr}${quote}`
								},
								selection: { anchor: start + attr.length + 1 },
								userEvent: 'input.complete'
							});
						}
					})
				)
			};
		}

		const formula = formulaContext(ctx.state, ctx.pos);
		if (formula && (formula.partial || ctx.explicit)) {
			return {
				from: formula.tokenFrom,
				to: formula.to,
				options: formula.symbols.map(
					(symbol): Completion => ({
						label: symbol.label,
						type: 'variable',
						detail: symbol.detail,
						apply: symbol.label
					})
				)
			};
		}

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

		const ctorValue = constructorValueContext(ctx.state, ctx.pos);
		if (ctorValue) {
			return {
				from: ctorValue.tokenFrom,
				to: ctorValue.to,
				options: ctorValue.options.map(
					(option): Completion => ({
						label: option.label,
						type: 'property',
						detail: option.detail,
						apply: (view, _completion, from, to) => {
							const pos = view.state.selection.main.head;
							const current = constructorValueContext(view.state, pos);
							const start = current ? current.tokenFrom : from;
							const end = current ? current.to : pos;
							if (current?.quoted) {
								const hasClosing = view.state.doc.sliceString(pos, pos + 1) === current.quote;
								view.dispatch({
									changes: {
										from: start,
										to: end,
										insert: hasClosing ? option.label : `${option.label}${current.quote}`
									},
									selection: { anchor: start + option.label.length + 1 },
									userEvent: 'input.complete'
								});
							} else {
								const insert = option.quoted ? `"${option.label}"` : option.label;
								view.dispatch({
									changes: { from: start, to: end, insert },
									selection: { anchor: start + insert.length },
									userEvent: 'input.complete'
								});
							}
						}
					})
				)
			};
		}

		const ctor = constructorArgContext(ctx.state, ctx.pos);
		if (ctor) {
			const params = (CONSTRUCTOR_PARAMS[ctor.className] ?? []).filter((p) => !ctor.used.has(p.name));
			if (params.length) {
				return {
					from: ctor.tokenFrom,
					to: ctx.pos,
					options: params.map(
						(param): Completion => ({
							label: param.name,
							type: 'property',
							detail: `${param.type}${param.def !== undefined ? ` = ${param.def}` : ''} · ${param.detail}`,
							apply: `${param.name}=`
						})
					)
				};
			}
		}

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
					syntaxHighlighting(editorHighlight),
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
