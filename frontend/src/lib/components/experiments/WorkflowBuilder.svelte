<script lang="ts">
	import { Plus } from '@lucide/svelte';

	interface TaskTypeInfo {
		type: string;
		schema: any;
	}

	interface Props {
		tasks?: any[];
		taskTypes?: TaskTypeInfo[];
		detectorNames?: string[];
		detectorChannels?: any[];
		supplies?: any[];
		digitizers?: any[];
	}

	let {
		tasks = $bindable([]),
		taskTypes = [],
		detectorNames = [],
		detectorChannels = [],
		supplies = [],
		digitizers = []
	}: Props = $props();

	// Draft task being edited; null = modal closed. index -1 = new task.
	let editingIndex = $state<number | null>(null);
	let draft = $state<any>(null);
	let editorError = $state<string | null>(null);
	let dragIndex = $state<number | null>(null);
	let dragOverIndex = $state<number | null>(null);
	// Range-generator state for the scan point editors.
	let rangeStart = $state(0);
	let rangeStop = $state(500);
	let rangeStep = $state(100);
	let channelRanges = $state<Record<string, { start: number; stop: number; step: number }>>({});
	let scanGenRows = $state<any[]>([]);

	function rangePoints(start: number, stop: number, step: number): number[] {
		if (!Number.isFinite(start) || !Number.isFinite(stop) || !(step > 0)) return [];
		const dir = stop >= start ? 1 : -1;
		const points: number[] = [];
		let value = start;
		while (dir * (value - stop) <= 1e-9 && points.length < 10000) {
			points.push(Math.round(value * 1e10) / 1e10);
			value += dir * step;
		}
		return points.length ? points : [start];
	}

	function seedEditorState() {
		const params = draft?.params ?? {};
		const common: number[] = Array.isArray(params.voltage_points) ? params.voltage_points : [];
		rangeStart = common[0] ?? 0;
		rangeStop = common.length > 1 ? common[common.length - 1] : rangeStart;
		rangeStep = common.length > 1 ? Math.abs(common[1] - common[0]) || 100 : 100;
		channelRanges = {};
		for (const dc of detectorChannels) {
			const base = dc.working_value ?? 0;
			const entry = (params.channel_points ?? []).find(
				(e: any) => e.detector === dc.detector && e.channel === dc.label
			);
			const pts: number[] = entry?.points ?? [];
			channelRanges[channelKey(dc)] = {
				start: pts[0] ?? base,
				stop: pts.length > 1 ? pts[pts.length - 1] : pts[0] ?? base,
				step: pts.length > 1 ? Math.abs(pts[1] - pts[0]) || 100 : 100
			};
		}
		const firstPoint = Array.isArray(params.voltage_points) ? params.voltage_points[0] : undefined;
		scanGenRows =
			Array.isArray(firstPoint) && firstPoint.length
				? firstPoint.map((ch: any) => ({
						slot: ch.slot ?? 0,
						channel: ch.channel ?? 0,
						start: ch.voltage ?? 0,
						stop: ch.voltage ?? 0,
						step: 100
					}))
				: [{ slot: 0, channel: 0, start: 0, stop: 500, step: 100 }];
	}

	function channelKey(dc: any): string {
		return `${dc.detector}:${dc.label}`;
	}

	function channelEntry(dc: any): any {
		return (draft.params.channel_points ?? []).find(
			(e: any) => e.detector === dc.detector && e.channel === dc.label
		);
	}

	function toggleChannelPoints(dc: any, on: boolean) {
		const current: any[] = Array.isArray(draft.params.channel_points)
			? [...draft.params.channel_points]
			: [];
		draft.params.channel_points = on
			? [
					...current.filter((e) => !(e.detector === dc.detector && e.channel === dc.label)),
					{ detector: dc.detector, channel: dc.label, points: [dc.working_value ?? 0] }
				]
			: current.filter((e) => !(e.detector === dc.detector && e.channel === dc.label));
	}

	function generateChannelPoints(dc: any) {
		const entry = channelEntry(dc);
		const r = channelRanges[channelKey(dc)];
		if (entry && r) entry.points = rangePoints(r.start, r.stop, r.step);
	}

	function scanPoints(): any[] {
		if (!Array.isArray(draft.params.voltage_points)) draft.params.voltage_points = [];
		return draft.params.voltage_points;
	}

	function addScanPoint() {
		const points = scanPoints();
		const last = points[points.length - 1];
		points.push(last ? last.map((ch: any) => ({ ...ch })) : [{ slot: 0, channel: 0, voltage: 100 }]);
		draft.params.voltage_points = [...points];
	}

	function removeScanPoint(index: number) {
		draft.params.voltage_points = scanPoints().filter((_: any, i: number) => i !== index);
	}

	function addScanChannel(pointIndex: number) {
		const points = scanPoints();
		points[pointIndex] = [...points[pointIndex], { slot: 0, channel: 0, voltage: 100 }];
		draft.params.voltage_points = [...points];
	}

	function removeScanChannel(pointIndex: number, chIndex: number) {
		const points = scanPoints();
		points[pointIndex] = points[pointIndex].filter((_: any, i: number) => i !== chIndex);
		draft.params.voltage_points = [...points];
	}

	function generateScanPoints() {
		const columns = scanGenRows.map((row) => ({
			slot: row.slot,
			channel: row.channel,
			points: rangePoints(row.start, row.stop, row.step)
		}));
		if (!columns.length || columns.some((c) => c.points.length === 0)) {
			editorError = 'Range generator needs at least one channel with a valid step.';
			return;
		}
		const count = columns[0].points.length;
		if (columns.some((c) => c.points.length !== count)) {
			editorError = 'All generator ranges must produce the same number of points.';
			return;
		}
		editorError = null;
		draft.params.voltage_points = Array.from({ length: count }, (_, i) =>
			columns.map((c) => ({ slot: c.slot, channel: c.channel, voltage: c.points[i] }))
		);
	}

	function schemaFor(type: string): any {
		return taskTypes.find((info) => info.type === type)?.schema ?? { properties: {} };
	}

	function entries(value: any): [string, any][] {
		return Object.entries(value ?? {});
	}

	// Voltage-point editors are wide; render them last, full width.
	function orderedEntries(value: any): [string, any][] {
		const all = entries(value);
		const isPoints = ([key]: [string, any]) => key === 'voltage_points' || key === 'channel_points';
		return [...all.filter((e) => !isPoints(e)), ...all.filter(isPoints)];
	}

	const DIGITIZER_ONLY = new Set([
		'digitizer_id',
		'trigger_mode',
		'trigger_frequency_hz',
		'sampling_frequency_hz',
		'number_of_triggers',
		'record_length',
		'post_trigger_size',
		'dc_offset',
		'channels'
	]);
	const FAST_TRIGGER_ONLY = new Set([
		'fast_trigger_digitizing',
		'fast_trigger_threshold',
		'fast_trigger_dc_offset',
		'fast_trigger_edge'
	]);

	function digitizerModelLabel(boardModel: number): string {
		if (boardModel === 18) return 'DT5742';
		if (boardModel === 27) return 'DT5743';
		return `DT${boardModel}`;
	}

	function selectedDigitizerSupportsFastTrigger(): boolean {
		// DT5742 is board_model 18 (X742 driver).
		return digitizers.find((d: any) => d.id === draft?.params?.digitizer_id)?.board_model === 18;
	}

	function fieldVisible(key: string): boolean {
		if (!draft || draft.type !== 'scan') return true;
		const scanType = draft.params.scan_type ?? 'hv_scan';
		if (FAST_TRIGGER_ONLY.has(key)) {
			return scanType === 'digitizer_scan' && selectedDigitizerSupportsFastTrigger();
		}
		if (DIGITIZER_ONLY.has(key)) return scanType === 'digitizer_scan';
		return true;
	}

	function unwrap(prop: any): any {
		if (!prop) return {};
		const branches = prop.anyOf ?? prop.oneOf;
		if (Array.isArray(branches)) {
			const nonNull = branches.filter((branch: any) => branch.type !== 'null');
			if (nonNull.length === 1) {
				const inner = unwrap(nonNull[0]);
				return {
					...inner,
					title: prop.title ?? inner.title,
					description: prop.description ?? inner.description,
					default: prop.default ?? inner.default
				};
			}
		}
		return prop;
	}

	function optionsFor(prop: any): string[] {
		const field = unwrap(prop);
		if (!field) return [];
		if (Array.isArray(field.enum)) return field.enum.map((value: any) => String(value));
		const pattern = field.pattern;
		if (typeof pattern === 'string') {
			const match = /^\^\(?([\w-]+(?:\|[\w-]+)*)\)?\$$/.exec(pattern);
			if (match) return match[1].split('|');
		}
		return [];
	}

	function parseList(text: string, itemType: string | undefined): any[] {
		const items = text
			.split(',')
			.map((value) => value.trim())
			.filter(Boolean);
		if (itemType === 'number' || itemType === 'integer') {
			return items.map(Number).filter((value: number) => !Number.isNaN(value));
		}
		if (itemType === 'boolean') {
			return items.map((value) => value.toLowerCase() === 'true' || value === '1');
		}
		return items;
	}

	function defaultsFor(type: string): Record<string, any> {
		const schema = schemaFor(type);
		const properties = schema.properties ?? {};
		const params: Record<string, any> = {};
		for (const [key, prop] of Object.entries<any>(properties)) {
			if (prop.default !== undefined) params[key] = prop.default;
		}
		for (const key of schema.required ?? []) {
			if (key in params) continue;
			const prop = properties[key] ?? {};
			const options = optionsFor(prop);
			if (options.length) params[key] = options[0];
			else if (prop.type === 'array') params[key] = [];
			else if (prop.type === 'boolean') params[key] = false;
			else if (prop.type === 'number' || prop.type === 'integer') params[key] = 0;
			else params[key] = '';
		}
		return params;
	}

	function summary(task: any): string {
		const params = task?.params ?? {};
		const keys = [
			'detector_names',
			'detectors',
			'detector',
			'target_state',
			'duration_s',
			'duration_seconds',
			'trigger_mode',
			'env_correction_mode'
		];
		const parts: string[] = [];
		for (const key of keys) {
			const value = params[key];
			if (value === undefined || value === null) continue;
			if (Array.isArray(value) && value.length === 0) continue;
			parts.push(Array.isArray(value) ? value.join(', ') : String(value));
			if (parts.length >= 3) break;
		}
		return parts.join(' · ');
	}

	function openEditor(index: number) {
		editingIndex = index;
		draft = JSON.parse(JSON.stringify(tasks[index]));
		editorError = null;
		seedEditorState();
	}

	function openNew() {
		const type = taskTypes[0]?.type ?? 'wait';
		editingIndex = -1;
		draft = { type, params: defaultsFor(type) };
		editorError = null;
		seedEditorState();
	}

	function closeEditor() {
		editingIndex = null;
		draft = null;
		editorError = null;
	}

	function changeDraftType(type: string) {
		draft.type = type;
		draft.params = defaultsFor(type);
		seedEditorState();
	}

	function setParam(key: string, value: any) {
		draft.params[key] = value;
	}

	function isDetectorList(key: string, prop: any): boolean {
		return (
			(key === 'detector_names' || key === 'detectors') &&
			(prop?.type === 'array' ? prop.items?.type === 'string' : true)
		);
	}

	function isDetectorSingle(key: string): boolean {
		return key === 'detector';
	}

	function toggleDetector(key: string, name: string, checked: boolean) {
		const current: string[] = Array.isArray(draft.params[key]) ? [...draft.params[key]] : [];
		draft.params[key] = checked
			? [...current.filter((item) => item !== name), name]
			: current.filter((item) => item !== name);
	}

	function missingRequired(): string[] {
		const schema = schemaFor(draft.type);
		return (schema.required ?? []).filter((key: string) => {
			const value = draft.params[key];
			return (
				value === undefined ||
				value === null ||
				value === '' ||
				(Array.isArray(value) && value.length === 0)
			);
		});
	}

	function saveDraft() {
		if (draft.type === 'scan') {
			const scanType = draft.params.scan_type ?? 'hv_scan';
			if (scanType !== 'digitizer_scan') {
				for (const key of [...DIGITIZER_ONLY, ...FAST_TRIGGER_ONLY]) delete draft.params[key];
			} else if (!selectedDigitizerSupportsFastTrigger()) {
				for (const key of FAST_TRIGGER_ONLY) delete draft.params[key];
			}
		}
		const missing = missingRequired();
		if (missing.length) {
			editorError = `Missing required: ${missing.join(', ')}`;
			return;
		}
		if (draft.type === 'unified_scan') {
			const common = draft.params.voltage_points ?? [];
			const perChannel = draft.params.channel_points ?? [];
			if (common.length && perChannel.length) {
				editorError = 'Use either common voltage points or per-channel points, not both.';
				return;
			}
			if (!common.length && !perChannel.length) {
				editorError = 'Set common voltage points or enable at least one per-channel scan.';
				return;
			}
			if (perChannel.length) {
				const lengths = new Set(perChannel.map((e: any) => (e.points ?? []).length));
				if (lengths.size > 1) {
					editorError = 'All per-channel point lists must have the same length.';
					return;
				}
				if (perChannel.some((e: any) => !(e.points ?? []).length)) {
					editorError = 'Every enabled channel needs at least one voltage point.';
					return;
				}
			}
		}
		if (editingIndex === -1) {
			tasks = [...tasks, draft];
		} else if (editingIndex !== null) {
			const copy = [...tasks];
			copy[editingIndex] = draft;
			tasks = copy;
		}
		closeEditor();
	}

	function removeTask(index: number) {
		tasks = tasks.filter((_: any, i: number) => i !== index);
	}

	function moveTask(index: number, delta: number) {
		const next = index + delta;
		if (next < 0 || next >= tasks.length) return;
		const copy = [...tasks];
		[copy[index], copy[next]] = [copy[next], copy[index]];
		tasks = copy;
	}

	function dropTask(index: number) {
		if (dragIndex === null || dragIndex === index) {
			dragIndex = null;
			dragOverIndex = null;
			return;
		}
		const copy = [...tasks];
		const [moved] = copy.splice(dragIndex, 1);
		copy.splice(index, 0, moved);
		tasks = copy;
		dragIndex = null;
		dragOverIndex = null;
	}
</script>

<div class="flex flex-col gap-2" role="list">
	{#each tasks as task, i (i)}
		<div
			class="flex items-center gap-2 rounded-box border bg-base-100 p-2 {dragOverIndex === i ? 'border-primary' : 'border-base-300'}"
			role="listitem"
			draggable="true"
			ondragstart={() => (dragIndex = i)}
			ondragover={(e) => {
				e.preventDefault();
				dragOverIndex = i;
			}}
			ondragleave={() => {
				if (dragOverIndex === i) dragOverIndex = null;
			}}
			ondrop={(e) => {
				e.preventDefault();
				dropTask(i);
			}}
			ondragend={() => {
				dragIndex = null;
				dragOverIndex = null;
			}}
		>
			<span class="cursor-grab badge badge-neutral badge-sm" title="Drag to reorder">{i + 1}</span>
			<button type="button" class="flex min-w-0 flex-1 flex-col items-start text-left" onclick={() => openEditor(i)}>
				<span class="font-mono text-sm font-semibold">{task.type}</span>
				<span class="truncate text-xs opacity-60">{summary(task) || 'no parameters'}</span>
			</button>
			<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, -1)} disabled={i === 0}>↑</button>
			<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, 1)} disabled={i === tasks.length - 1}>↓</button>
			<button class="btn btn-ghost btn-xs text-error" onclick={() => removeTask(i)}>✕</button>
		</div>
	{:else}
		<p class="text-sm opacity-60">No tasks yet. Add one below.</p>
	{/each}
	<button class="btn btn-outline btn-sm self-start" onclick={openNew}>
		<Plus size={14} /> Add task
	</button>
</div>

{#if draft}
	<div class="modal modal-open" role="dialog">
		<div class="modal-box max-h-[85vh] max-w-3xl overflow-y-auto">
			<h3 class="text-lg font-bold">
				{editingIndex === -1 ? 'Add task' : `Edit task ${(editingIndex ?? 0) + 1}`}
			</h3>
			<div class="mt-3 flex flex-col gap-4">
				<div class="form-control flex flex-col">
					<span class="label-text">Task type</span>
					<select
						class="select select-bordered w-full"
						value={draft.type}
						onchange={(e) => changeDraftType(e.currentTarget.value)}
					>
						{#each taskTypes as info (info.type)}
							<option value={info.type}>{info.type}</option>
						{/each}
					</select>
					{#if schemaFor(draft.type).description}
						<span class="text-sm opacity-60">{schemaFor(draft.type).description}</span>
					{/if}
				</div>

				<div class="grid gap-4 md:grid-cols-2">
					{#each orderedEntries(schemaFor(draft.type).properties) as [key, prop]}
						{@const field = unwrap(prop)}
						{@const options = optionsFor(field)}
						{@const required = (schemaFor(draft.type).required ?? []).includes(key)}
						{#if fieldVisible(key)}
						<div class="form-control flex flex-col {(key === 'voltage_points' || key === 'channel_points') && (draft.type === 'scan' || draft.type === 'unified_scan') ? 'md:col-span-2' : ''}">
							<span class="label-text">
								{field.title ?? key}{#if required}<span class="text-error"> *</span>{/if}
							</span>
							{#if isDetectorList(key, field)}
								<div class="flex flex-wrap gap-x-3 gap-y-1 rounded-box border border-base-300 p-2">
									{#each detectorNames as name (name)}
										<label class="label cursor-pointer gap-2">
											<input
												type="checkbox"
												class="checkbox checkbox-sm"
												checked={(draft.params[key] ?? []).includes(name)}
												onchange={(e) => toggleDetector(key, name, e.currentTarget.checked)}
											/>
											<span class="label-text">{name}</span>
										</label>
									{:else}
										<span class="text-sm opacity-60">No detectors in the active definition.</span>
									{/each}
								</div>
								<span class="text-sm opacity-60">
									{key === 'detectors' ? 'Leave empty to use all detectors.' : 'From the active definition.'}
								</span>
							{:else if draft.type === 'unified_scan' && key === 'voltage_points'}
								<div class="flex flex-col gap-2">
									<input
										class="input input-bordered w-full"
										placeholder="comma-separated voltages, e.g. 0, 100, 200"
										value={(draft.params[key] ?? []).join(', ')}
										onchange={(e) => setParam(key, parseList(e.currentTarget.value, 'number'))}
									/>
									<div class="flex items-end gap-1">
										<label class="flex flex-col text-xs">Start<input type="number" class="input input-bordered input-sm w-20" bind:value={rangeStart} /></label>
										<label class="flex flex-col text-xs">Stop<input type="number" class="input input-bordered input-sm w-20" bind:value={rangeStop} /></label>
										<label class="flex flex-col text-xs">Step<input type="number" class="input input-bordered input-sm w-20" bind:value={rangeStep} /></label>
										<button type="button" class="btn btn-outline btn-sm" onclick={() => setParam(key, rangePoints(rangeStart, rangeStop, rangeStep))}>Generate</button>
									</div>
									<span class="text-sm opacity-60">Applied to every HV channel. Use per-channel points below for different voltages per detector channel.</span>
								</div>
							{:else if draft.type === 'unified_scan' && key === 'channel_points'}
								<div class="flex flex-col gap-2 md:col-span-2">
									{#each detectorChannels as dc (channelKey(dc))}
										{@const entry = channelEntry(dc)}
										{@const rkey = channelKey(dc)}
										<div class="rounded-box border border-base-300 p-2">
											<label class="label cursor-pointer gap-2 justify-start">
												<input
													type="checkbox"
													class="checkbox checkbox-sm"
													checked={!!entry}
													onchange={(e) => toggleChannelPoints(dc, e.currentTarget.checked)}
												/>
												<span class="label-text">{dc.detector} / {dc.label}</span>
												<span class="text-xs opacity-60">PS{dc.power_supply_id} slot {dc.slot} ch {dc.channel}</span>
											</label>
											{#if entry}
												<input
													class="input input-bordered input-sm w-full"
													placeholder="comma-separated voltages"
													value={(entry.points ?? []).join(', ')}
													onchange={(e) => (entry.points = parseList(e.currentTarget.value, 'number'))}
												/>
												<div class="mt-1 flex items-end gap-1">
													<label class="flex flex-col text-xs">Start<input type="number" class="input input-bordered input-sm w-20" bind:value={channelRanges[rkey].start} /></label>
													<label class="flex flex-col text-xs">Stop<input type="number" class="input input-bordered input-sm w-20" bind:value={channelRanges[rkey].stop} /></label>
													<label class="flex flex-col text-xs">Step<input type="number" class="input input-bordered input-sm w-20" bind:value={channelRanges[rkey].step} /></label>
													<button type="button" class="btn btn-outline btn-sm" onclick={() => generateChannelPoints(dc)}>Generate</button>
												</div>
											{/if}
										</div>
									{:else}
										<span class="text-sm opacity-60">No HV detector channels in the active definition.</span>
									{/each}
									<span class="text-sm opacity-60">Point i sets each enabled channel to its i-th voltage. All lists must have the same length; unlisted channels are left untouched.</span>
								</div>
							{:else if draft.type === 'scan' && key === 'voltage_points'}
								<div class="flex flex-col gap-2 md:col-span-2">
									{#each draft.params.voltage_points ?? [] as point, pi (pi)}
										<div class="rounded-box border border-base-300 p-2">
											<div class="flex items-center justify-between">
												<span class="text-sm font-bold">Point {pi + 1}</span>
												<button type="button" class="btn btn-ghost btn-xs text-error" onclick={() => removeScanPoint(pi)}>Remove</button>
											</div>
											<div class="grid grid-cols-3 gap-1 text-xs font-bold"><span>Slot</span><span>Channel</span><span>Voltage (V)</span></div>
											{#each point as ch, ci (ci)}
												<div class="grid grid-cols-3 gap-1 items-center">
													<input type="number" class="input input-bordered input-sm" bind:value={ch.slot} />
													<input type="number" class="input input-bordered input-sm" bind:value={ch.channel} />
													<div class="flex items-center gap-1">
														<input type="number" step="any" class="input input-bordered input-sm flex-1" bind:value={ch.voltage} />
														<button type="button" class="btn btn-ghost btn-xs text-error" onclick={() => removeScanChannel(pi, ci)}>×</button>
													</div>
												</div>
											{/each}
											<button type="button" class="btn btn-ghost btn-xs" onclick={() => addScanChannel(pi)}>+ Add channel</button>
										</div>
									{/each}
									<button type="button" class="btn btn-outline btn-sm self-start" onclick={addScanPoint}>+ Add point</button>
									<div class="divider my-1">Generate from range</div>
									<div class="grid grid-cols-5 gap-1 text-xs font-bold"><span>Slot</span><span>Channel</span><span>Start</span><span>Stop</span><span>Step</span></div>
									{#each scanGenRows as row, i (i)}
										<div class="grid grid-cols-5 gap-1 items-center">
											<input type="number" class="input input-bordered input-sm" bind:value={row.slot} />
											<input type="number" class="input input-bordered input-sm" bind:value={row.channel} />
											<input type="number" step="any" class="input input-bordered input-sm" bind:value={row.start} />
											<input type="number" step="any" class="input input-bordered input-sm" bind:value={row.stop} />
											<div class="flex items-center gap-1">
												<input type="number" step="any" class="input input-bordered input-sm flex-1" bind:value={row.step} />
												<button type="button" class="btn btn-ghost btn-xs text-error" onclick={() => (scanGenRows = scanGenRows.filter((_: any, j: number) => j !== i))}>×</button>
											</div>
										</div>
									{/each}
									<div class="flex gap-1">
										<button type="button" class="btn btn-ghost btn-sm" onclick={() => (scanGenRows = [...scanGenRows, { slot: 0, channel: 0, start: 0, stop: 500, step: 100 }])}>+ Add channel</button>
										<button type="button" class="btn btn-outline btn-sm" onclick={generateScanPoints}>Generate points</button>
									</div>
								</div>
							{:else if draft.type === 'scan' && key === 'power_supply_id' && supplies.length}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => {
										const v = e.currentTarget.value;
										setParam(key, v === '' ? null : Number(v));
									}}
								>
									<option value="">None</option>
									{#each supplies as ps (ps.id)}
										<option value={ps.id}>{ps.name ?? `Power supply ${ps.id}`}</option>
									{/each}
								</select>
							{:else if draft.type === 'scan' && key === 'digitizer_id' && digitizers.length}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => {
										const v = e.currentTarget.value;
										setParam(key, v === '' ? null : Number(v));
									}}
								>
									<option value="">None</option>
									{#each digitizers as dig (dig.id)}
										<option value={dig.id}>{dig.name ?? `Digitizer`} ({digitizerModelLabel(dig.board_model)}) id{dig.id}</option>
									{/each}
								</select>
							{:else if isDetectorSingle(key)}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => setParam(key, e.currentTarget.value)}
								>
									<option value="" disabled>…</option>
									{#each detectorNames as name (name)}
										<option value={name}>{name}</option>
									{/each}
								</select>
							{:else if options.length}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => setParam(key, e.currentTarget.value)}
								>
									<option value="" disabled>…</option>
									{#each options as option}
										<option value={option}>{option}</option>
									{/each}
								</select>
							{:else if field.type === 'boolean'}
								<input
									type="checkbox"
									class="toggle"
									checked={!!draft.params[key]}
									onchange={(e) => setParam(key, e.currentTarget.checked)}
								/>
							{:else if field.type === 'number' || field.type === 'integer'}
								<input type="number" class="input input-bordered w-full" bind:value={draft.params[key]} />
							{:else if field.type === 'array' && ['string', 'number', 'integer', 'boolean'].includes(field.items?.type ?? '')}
								<input
									class="input input-bordered w-full"
									placeholder="comma-separated"
									value={(draft.params[key] ?? []).join(', ')}
									onchange={(e) => setParam(key, parseList(e.currentTarget.value, field.items?.type))}
								/>
							{:else if field.type === 'string'}
								<input class="input input-bordered w-full" bind:value={draft.params[key]} />
							{:else}
								<textarea
									class="textarea textarea-bordered w-full font-mono text-sm"
									rows="3"
									placeholder="JSON value"
									value={JSON.stringify(draft.params[key] ?? null, null, 2)}
									oninput={(e) => {
										try {
											setParam(key, JSON.parse(e.currentTarget.value));
										} catch {}
									}}
								></textarea>
							{/if}
							{#if field.description}
								<span class="text-sm opacity-60">{field.description}</span>
							{/if}
						</div>
						{/if}
					{/each}
				</div>
				{#if editorError}
					<div class="alert alert-error">{editorError}</div>
				{/if}
			</div>
			<div class="modal-action">
				<button class="btn btn-ghost" onclick={closeEditor}>Cancel</button>
				<button class="btn btn-primary" onclick={saveDraft}>Save task</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={closeEditor}></div>
	</div>
{/if}
