export interface GuidePage {
  slug: string;
  title: string;
  markdown: string;
}

// Order and titles for the help navigation. The markdown files are the content.
const files = import.meta.glob('./guide/*.md', {
  query: '?raw',
  import: 'default',
  eager: true
}) as Record<string, string>;

const pages = [
  { slug: '', title: 'Start here', file: './guide/index.md' },
  { slug: 'overview', title: 'Overview', file: './guide/overview.md' },
  { slug: 'scans', title: 'Scans', file: './guide/scans.md' },
  { slug: 'scan-detail', title: 'Scan detail', file: './guide/scan-detail.md' },
  { slug: 'hardware', title: 'Hardware', file: './guide/hardware.md' },
  { slug: 'detectors', title: 'Detectors', file: './guide/detectors.md' },
  { slug: 'vme', title: 'VME modules', file: './guide/vme.md' },
  { slug: 'sensors', title: 'Sensors', file: './guide/sensors.md' },
  { slug: 'administration', title: 'Administration', file: './guide/administration.md' },
  { slug: 'reference', title: 'Reference', file: './guide/reference.md' }
];

export const guidePages: GuidePage[] = pages.map((page) => ({
  ...page,
  markdown: files[page.file] ?? ''
}));
