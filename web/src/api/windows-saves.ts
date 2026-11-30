import { contentAPI, contentURL } from './content-client.js';
import type {
  WindowsSaveApply,
  WindowsSavePreview,
  WindowsSaveResult,
  WindowsSaveSource,
} from './generated/types.gen.js';

export const windowsSavesPath = (projectId: string) =>
  `projects/${encodeURIComponent(projectId)}/windows-saves`;

export const previewWindowsSaves = (path: string, source: WindowsSaveSource) =>
  contentAPI<WindowsSavePreview>(`${path}/preview`, source);

export const applyWindowsSaves = (path: string, request: WindowsSaveApply) =>
  contentAPI<WindowsSaveResult>(`${path}/apply`, request);

export const windowsSaveBackupURL = (path: string, backupId: string) =>
  contentURL(`${path}/backups/${encodeURIComponent(backupId)}`);
